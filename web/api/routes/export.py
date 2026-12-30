"""CSV downloads of what the register and search pages show, without paging."""

import asyncio
import csv
import io
import re
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response

from ..auth import Viewer
from ..deps import Amount, Day, Db, Guid, Read
from ..errors import ApiError

router = APIRouter()

PAGE = 1000
MAX_ROWS = 50_000
NUMBER = re.compile(r"-?[0-9]+(\.[0-9]+)?")
FORMULA = re.compile(r"\s*[=+\-@\uff1d\uff0b\uff0d\uff20]")


def safe(value) -> str:
    """Spreadsheets run a cell that starts like a formula, and other people write these texts.
    A leading apostrophe makes the cell plain text. Plain numbers are left alone."""
    text = "" if value is None else str(value)
    return f"'{text}" if FORMULA.match(text) and not NUMBER.fullmatch(text) else text


def csv_response(name: str, header: list[str], rows) -> Response:
    out = io.StringIO(newline="")
    writer = csv.writer(out, quoting=csv.QUOTE_ALL)
    writer.writerow(header)
    writer.writerows([safe(cell) for cell in row] for row in rows)
    return Response(
        out.getvalue().encode("utf-8-sig"),  # Excel needs the mark to read accents.
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


async def everything(read: Read, db: Db, op: str, **args) -> list[dict]:
    """All pages. If anyone changes the book meanwhile, start again, so that the running
    balances in one file always belong together."""
    for _ in range(3):
        before = _writes(db)
        items, cursor = [], None
        while True:
            try:
                page = await read(op, limit=PAGE, cursor=cursor, **args)
            except ApiError as exc:
                if exc.code == "stale":
                    break
                raise
            items += page["items"]
            cursor = page["next_cursor"]
            if len(items) > MAX_ROWS:
                raise ApiError("invalid", f"This is more than {MAX_ROWS:,} rows. Choose a shorter period.", "date_from")
            if cursor is None:
                if _writes(db) == before:
                    return items
                break
    raise ApiError("unavailable", "The book is being changed right now. Try the download again shortly.")


def _writes(db: Db) -> int:
    """Goes up with every write: each one starts by adding an audit row."""
    row = db.con.execute("SELECT seq FROM sqlite_sequence WHERE name = 'audit'").fetchone()
    return row[0] if row else 0


@router.get("/accounts/{id}/register.csv")
async def register_csv(
    user: Viewer,
    request: Request,
    read: Read,
    db: Db,
    id: Guid,
    date_from: Day | None = None,
    date_to: Day | None = None,
    order: Literal["asc", "desc"] = "desc",
):
    # Each page keeps the engine busy, so side by side these would hold up everyone's work.
    async with request.app.state.exports.turn():
        items = await everything(
            read, db, "accounts.register", account_id=id, date_from=date_from, date_to=date_to, order=order
        )

    def rows():
        for item in items:
            entry = item["transaction"]
            own = next(split for split in entry["splits"] if split["id"] == item["split_id"])
            yield (
                entry["date"], entry["num"], entry["description"], item["transfer_label"], own["memo"],
                entry["notes"], own["reconcile"], item["amount"], item["running_balance"],
            )  # fmt: skip

    header = ["Date", "Number", "Description", "Transfer", "Memo", "Notes", "Reconciled", "Amount", "Balance"]
    return await asyncio.to_thread(csv_response, "register.csv", header, rows())


@router.get("/search.csv")
async def search_csv(
    user: Viewer,
    request: Request,
    read: Read,
    db: Db,
    text: Annotated[str | None, Query(max_length=200)] = None,
    account_id: Guid | None = None,
    date_from: Day | None = None,
    date_to: Day | None = None,
    amount_min: Amount | None = None,
    amount_max: Amount | None = None,
):
    """One row for each split, so that every amount and account is there."""
    async with request.app.state.exports.turn():
        items = await everything(
            read, db, "transactions.list",
            text=text, account_id=account_id, date_from=date_from, date_to=date_to,
            amount_min=amount_min, amount_max=amount_max,
        )  # fmt: skip
    header = ["Date", "Number", "Description", "Notes", "Account", "Memo", "Action", "Reconciled",
              "Value", "Currency", "Amount", "Void", "Transaction"]  # fmt: skip
    rows = (
        (
            item["date"], item["num"], item["description"], item["notes"], split["account_name"],
            split["memo"], split["action"], split["reconcile"], split["value"], item["currency"],
            split["amount"], "yes" if item["void"] else "", item["id"],
        )
        for item in items
        for split in item["splits"]
    )  # fmt: skip
    return await asyncio.to_thread(csv_response, "search.csv", header, rows)
