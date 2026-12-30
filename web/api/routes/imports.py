"""Bank statement files: upload, review, confirm. Nothing reaches the book before confirm."""

import logging
import sqlite3
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import Field

from ..auth import Editor, Viewer
from ..bank_store import Imports
from ..child import read_statement
from ..deps import Body, Cursor, Db, Engine, Guid, Limit, Name, Read, Text, Version, VersionQuery, Write
from ..errors import ApiError

router = APIRouter(prefix="/imports")

Column = Annotated[int, Field(ge=0, lt=100)] | None
DateOrder = Literal["ymd", "mdy", "dmy"] | None
log = logging.getLogger("gncweb.imports")

ADDED = "The rows were added, but the answer was lost."
AGAIN = "Confirm again to see the result. Nothing is added twice."
NEW_IDS = (
    "This bank seems to change its transaction ids with every download. Many rows look like payments that are"
    " already in the book. Skip the ones that are."
)
UNDECIDED = {"near", "changed"}


class Mapping(Body):
    """Which CSV column is which, counting from 0. Use amount, or money_in and money_out."""

    delimiter: Literal[",", ";", "\t", "|"] = ","
    skip: Annotated[int, Field(ge=0, le=1000)] = 0
    date: Column = None
    description: Column = None
    amount: Column = None
    money_in: Column = None
    money_out: Column = None
    memo: Column = None
    num: Column = None
    category: Column = None
    fitid: Column = None
    negate: bool = False


class Options(Body):
    version: Version
    account_id: Guid = None
    date_format: DateOrder = None
    decimal: Literal[".", ","] | None = None
    mapping: Mapping = None


class RowChange(Body):
    row: Annotated[int, Field(ge=0)]
    action: Literal["add", "match", "skip"] = None
    account_id: Guid | None = None
    description: Text = None


class RowChanges(Body):
    version: Version
    rows: Annotated[list[RowChange], Field(min_length=1, max_length=5000)]


class Confirm(Body):
    version: Version


def _action(row: dict) -> str:
    if row["problem"]:
        return "skip"
    kind = row["match"] and row["match"]["kind"]
    if kind in UNDECIDED:
        return "review"  # Only a person can tell. Confirm refuses until they have.
    if kind:
        return "skip" if kind == "imported" else "match"
    return "add" if row["amount"].strip("0.") else "skip"


async def _prepare(read: Engine, imports: Imports, statement: dict, account_id: str | None, rows: list[dict]):
    """Rows with what the book says about them: duplicates and likely accounts."""
    for row in rows:
        row |= {"match": None, "suggested_account_id": None}
    if account_id:
        good = [row for row in rows if not row["problem"]]
        found = await read(
            "import.prepare",
            timeout=120,
            id=account_id,
            rows=good,
            currency=statement["currency"],
            posted=imports.posted(account_id, rows),
        )
        for row, item in zip(good, found["items"], strict=True):
            row |= {name: item[name] for name in ("match", "suggested_account_id", "problem")}
    return rows


def _fresh(rows: list[dict]) -> list[dict]:
    for row in rows:
        row |= {"account_id": row["suggested_account_id"], "action": _action(row)}
    return rows


async def _card_warning(read, account_id: str, rows: list[dict]) -> list[str]:
    """Many card companies show purchases as positive, which would import them as payments."""
    if (await read("accounts.get", id=account_id))["type"] != "CREDIT":
        return []
    signs = [row["amount"].startswith("-") for row in rows if not row["problem"] and row["amount"].strip("-0.")]
    if signs.count(False) <= signs.count(True):
        return []
    return ["Most rows in this file would lower what you owe on this card. If they are purchases, switch the signs."]


def _id_warning(rows: list[dict]) -> list[str]:
    """For a bank that gives the same payments new ids in every download."""
    new = [row for row in rows if not (row["match"] and row["match"]["kind"] == "imported")]
    renamed = sum(bool(row["match"] and row["match"]["other_id"]) for row in new)
    return [NEW_IDS] if renamed >= 3 and renamed * 2 >= len(new) else []


async def _draft(read, imports, parsed, statement, account_id, options) -> dict:
    """Everything a draft holds, from what the reader made of the file."""
    rows = statement.pop("rows")
    shown = {**statement, "format": parsed["format"], "needs": parsed["needs"], "csv": parsed.get("csv")}
    ready = not parsed["needs"]
    if ready:
        rows = await _prepare(read, imports, statement, account_id, rows)
        shown["warnings"] = [*shown["warnings"], *_id_warning(rows)]
        if account_id and "csv" in parsed and not options.get("negate"):
            shown["warnings"] = [*shown["warnings"], *await _card_warning(read, account_id, rows)]
    else:
        rows = [{**row, "match": None, "suggested_account_id": None} for row in rows]
    return {
        "status": "review" if ready else "options",
        "account_id": account_id,
        "options": options,
        "statement": shown,
        "rows": _fresh(rows),
    }


def _view(imports: Imports, id: str) -> dict:
    draft = imports.get(id)
    names = (
        "id file_name status account_id options statement rows version created_by created_at updated_by updated_at"
        " result"
    )
    shown = {name: draft[name] for name in names.split()}
    return {**shown, "imported_before": imports.imported_before(draft)}


@router.get("")
async def list_imports(
    user: Viewer, db: Db, status: Literal["open", "done"] | None = None, limit: Limit = 50, cursor: Cursor = None
):
    return Imports(db).recent(status, limit, cursor)


@router.post("", status_code=201)
async def upload(
    user: Editor,
    read: Read,
    db: Db,
    request: Request,
    filename: Annotated[Name, Query()],
    account_id: Guid | None = None,
):
    """The body is the file itself, sent as application/octet-stream. One draft per
    statement in it. `account_id` is where it goes, if the file does not say."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/octet-stream":
        raise ApiError("invalid", "Send the file as application/octet-stream.", "file")
    data = await request.body()
    if not data:
        raise ApiError("invalid", "The file is empty.", "file")
    imports, options = Imports(db), {}
    if account_id:
        await read("accounts.get", id=account_id)
    parsed = await read_statement(data, options)
    if account_id and "csv" in parsed and (saved := imports.mapping(account_id, parsed["csv"])):
        options = saved
        parsed = await read_statement(data, options)
    single, drafts = len(parsed["statements"]) == 1, []
    for statement in parsed["statements"]:
        target = (await read("import.find_account", bank_id=statement["bank_id"]))["account_id"]
        drafts.append(
            await _draft(read, imports, parsed, statement, account_id if single and account_id else target, options)
        )
    imports.expire()
    ids = imports.add_file(user.email, filename, data, drafts)
    return {"items": [_view(imports, id) for id in ids], "next_cursor": None}


@router.get("/{id}")
async def get(user: Viewer, db: Db, id: Guid):
    return _view(Imports(db), id)


@router.put("/{id}/options")
async def set_options(user: Editor, read: Read, db: Db, id: Guid, body: Options):
    """Choose the account, or how to read the file. The rows are read again, so earlier
    choices about them are lost."""
    imports = Imports(db)
    draft = imports.get(id, body.version)
    if draft["status"] in ("done", "confirming"):
        imports.save(user.email, id, body.version)  # Refuses, with the reason.
    given = body.model_dump(exclude_unset=True, exclude={"version", "account_id", "mapping"})
    options = {**draft["options"], **given}
    if body.mapping:
        chosen = body.mapping.model_dump()
        options = {**{name: options.get(name) for name in ("date_format", "decimal")}, **chosen}
    account_id = body.account_id or draft["account_id"]
    parsed = await read_statement(imports.data(draft["file_id"]), options)
    if draft["position"] >= len(parsed["statements"]):
        raise ApiError("invalid", "The file cannot be read that way.", "mapping")
    new = await _draft(read, imports, parsed, parsed["statements"][draft["position"]], account_id, options)
    imports.save(user.email, id, body.version, **new)
    if account_id and "csv" in parsed and new["status"] == "review":
        imports.save_mapping(user.email, account_id, parsed["csv"], _remembered(parsed, options))
    return _view(imports, id)


def _remembered(parsed: dict, options: dict) -> dict:
    return {**parsed["csv"]["mapping"], **{name: value for name, value in options.items() if value is not None}}


@router.patch("/{id}")
async def change_rows(user: Editor, db: Db, id: Guid, body: RowChanges):
    imports = Imports(db)
    draft = imports.get(id, body.version)
    rows = {row["row"]: row for row in draft["rows"]}
    for place, change in enumerate(body.rows):
        row, field = rows.get(change.row), f"rows.{place}"
        if row is None:
            raise ApiError("invalid", "That row is not in this file.", field)
        values = change.model_dump(exclude_unset=True, exclude={"row"})
        if values.get("action", "skip") != "skip" and row["problem"]:
            raise ApiError("invalid", row["problem"], f"{field}.action")
        if values.get("action") == "match" and not row["match"]:
            raise ApiError("invalid", "There is nothing to match this row to.", f"{field}.action")
        if values.get("action") == "match" and Decimal(row["match"]["amount"]) != Decimal(row["amount"]):
            raise ApiError("invalid", "The amount in the book is different. Skip or add this row.", f"{field}.action")
        row |= values
    imports.save(user.email, id, body.version, rows=draft["rows"])
    return _view(imports, id)


@router.post("/{id}/confirm")
async def confirm(user: Editor, read: Read, write: Write, db: Db, id: Guid, body: Confirm):
    """Adds every chosen row, or none. Confirming again returns the first result."""
    imports = Imports(db)
    draft = imports.get(id)
    if draft["status"] == "done":
        return _view(imports, id)
    draft = imports.get(id, body.version)
    if draft["status"] == "options":
        raise ApiError("conflict", "Say how to read this file first.")
    if not draft["account_id"]:
        raise ApiError("invalid", "Choose which account this statement is for.", "account_id")
    if undecided := [row for row in draft["rows"] if row["action"] == "review"]:
        count = len(undecided)
        what = "1 row" if count == 1 else f"{count} rows"
        raise ApiError("conflict", f"Decide what to do with {what} first.", f"rows.{undecided[0]['row']}.action")
    chosen = [row for row in draft["rows"] if row["action"] != "skip"]
    if missing := [row for row in chosen if row["action"] == "add" and not row["account_id"]]:
        raise ApiError("invalid", "Choose an account for every row.", f"rows.{missing[0]['row']}.account_id")
    names = ("row", "date", "amount", "description", "memo", "num", "fitid", "action", "account_id")
    rows = [
        {**{name: row[name] for name in names}, "match_id": row["match"] and row["match"]["split_id"]}
        for row in chosen
    ]
    posted = imports.posted(draft["account_id"], draft["rows"])  # As when they were matched.
    seen = sha256(repr(sorted(posted)).encode()).hexdigest()[:8]
    args = {
        "id": draft["account_id"],
        "draft_id": id,
        "request_id": f"import-{id}-{body.version}-{seen}",
        "rows": rows,
        "posted": posted,
        "bank_id": draft["statement"]["bank_id"],
        "taken": [r["match"]["split_id"] for r in draft["rows"] if r["action"] == "skip" and r["match"]],
    }
    imports.confirming(user.email, id)
    try:
        result = await write(user, "import.confirm", args, timeout=300)
    except ApiError as error:
        if error.unknown:
            raise await _lost(read, imports, id, rows) from None
        else:
            imports.reopen(id)
            if error.code == "stale":
                await _refresh(user, read, imports, id, body.version)
        raise
    try:
        imports.finish(user.email, id, result)
    except sqlite3.Error:
        log.exception("Import %s was saved, but its draft could not be closed", id)
        raise ApiError("unavailable", f"{ADDED} {AGAIN}", unknown=True) from None
    return _view(imports, id)


async def _lost(read, imports, id, rows) -> ApiError:
    """The engine stopped before it answered. It saves all or nothing, and that process is
    gone by now, so the book itself says which it was."""
    try:
        added = await read("import.added", draft_id=id, rows=[row["row"] for row in rows if row["action"] == "add"])
    except ApiError:
        what = "It is not known yet whether the rows were added."
    else:
        if not added["count"]:
            imports.reopen(id)
            return ApiError("unavailable", "The import did not finish, and nothing was added. Try again.", unknown=True)
        what = ADDED
    return ApiError("unavailable", f"{what} {AGAIN}", unknown=True)


async def _refresh(user, read, imports, id, version) -> None:
    """The book has moved on. Look again, keeping what the person chose where it still fits."""
    draft = imports.get(id)
    rows = [dict(row) for row in draft["rows"]]
    old = {row["row"]: dict(row) for row in rows}
    for row in await _prepare(read, imports, draft["statement"], draft["account_id"], rows):
        if row["match"] != old[row["row"]]["match"]:
            row["action"] = _action(row)
    statement = draft["statement"]
    others = [text for text in statement["warnings"] if text != NEW_IDS]
    statement = {**statement, "warnings": [*others, *_id_warning(rows)]}
    imports.save(user.email, id, version, rows=rows, statement=statement)


@router.delete("/{id}")
async def discard(user: Editor, db: Db, id: Guid, version: VersionQuery):
    Imports(db).discard(id, version)
    return {"id": id, "deleted": True}
