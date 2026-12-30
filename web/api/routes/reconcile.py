"""Reconciling an account with a statement. The draft is saved at every step, so leaving
the page postpones it and opening it again resumes it."""

from hashlib import sha256
from typing import Annotated

from fastapi import APIRouter
from pydantic import Field

from ..auth import Admin, Editor, Viewer
from ..bank_store import ReconcileDrafts
from ..deps import Amount, Body, Day, Db, Guid, Read, RequestId, Text, Version, VersionQuery, Write
from ..errors import ApiError

router = APIRouter()


class Start(Body):
    statement_date: Day
    ending_balance: Amount


class Change(Body):
    version: Version
    statement_date: Day = None
    ending_balance: Amount = None


class Marks(Body):
    split_ids: Annotated[list[Guid], Field(min_length=1, max_length=10000)]
    cleared: bool


class Finish(Body):
    version: Version


class Entry(Body):
    """Interest or a fee found on the statement. `amount` is positive when it adds to the
    account's balance and negative when it takes away."""

    request_id: RequestId
    date: Day
    amount: Amount
    account_id: Guid
    description: Annotated[Text, Field(min_length=1)]


class Undo(Body):
    statement_date: Day
    version: Version
    confirm: bool = False


async def _view(read: Read, draft: dict) -> dict:
    status = await read(
        "reconcile.status",
        id=draft["account_id"],
        statement_date=draft["statement_date"],
        ending_balance=draft["ending_balance"],
        marks=draft["marks"],
    )
    people = {name: draft[name] for name in ("version", "started_by", "started_at", "updated_by", "updated_at")}
    return {"account_id": status.pop("id"), **status, **people}


@router.get("/reconciliations/open")
async def open_drafts(user: Viewer, db: Db):
    return {"items": ReconcileDrafts(db).open(), "next_cursor": None}


@router.get("/accounts/{id}/reconcile")
async def current(user: Viewer, read: Read, db: Db, id: Guid):
    return await _view(read, ReconcileDrafts(db).get(id))


@router.post("/accounts/{id}/reconcile", status_code=201)
async def start(user: Editor, read: Read, db: Db, id: Guid, body: Start):
    # The engine checks the account, date and amount before anything is stored.
    await read("reconcile.status", id=id, **body.model_dump())
    drafts = ReconcileDrafts(db)
    drafts.start(user.email, id, body.statement_date, body.ending_balance)
    return await _view(read, drafts.get(id))


@router.patch("/accounts/{id}/reconcile")
async def change(user: Editor, read: Read, db: Db, id: Guid, body: Change):
    drafts = ReconcileDrafts(db)
    values = body.model_dump(exclude_unset=True, exclude={"version"})
    draft = {**drafts.get(id, body.version), **values}
    await _view(read, draft)
    drafts.change(user.email, id, body.version, values)
    return await _view(read, drafts.get(id))


@router.delete("/accounts/{id}/reconcile")
async def discard(user: Editor, db: Db, id: Guid, version: VersionQuery):
    ReconcileDrafts(db).discard(id, version)
    return {"account_id": id, "deleted": True}


@router.post("/accounts/{id}/reconcile/marks")
async def mark(user: Editor, read: Read, db: Db, id: Guid, body: Marks):
    drafts = ReconcileDrafts(db)
    drafts.mark(user.email, id, dict.fromkeys(body.split_ids, body.cleared))
    return await _view(read, drafts.get(id))


@router.post("/accounts/{id}/reconcile/suggest")
async def suggest(user: Editor, read: Read, db: Db, id: Guid):
    """The only set of transactions that adds up. Nothing is ticked until they are sent
    to `marks`. `split_ids` is null when there is no single answer."""
    draft = ReconcileDrafts(db).get(id)
    return await read(
        "reconcile.suggest",
        id=id,
        statement_date=draft["statement_date"],
        ending_balance=draft["ending_balance"],
    )


@router.post("/accounts/{id}/reconcile/entry", status_code=201)
async def entry(user: Editor, read: Read, write: Write, db: Db, id: Guid, body: Entry):
    """Add interest or a fee, already ticked."""
    drafts = ReconcileDrafts(db)
    if body.date > drafts.get(id)["statement_date"]:
        raise ApiError("invalid", "The date must not be after the statement date.", "date")
    other = body.amount[1:] if body.amount.startswith("-") else f"-{body.amount}"
    made = await write(
        user,
        "transactions.create",
        {
            "request_id": body.request_id,
            "date": body.date,
            "description": body.description,
            "splits": [
                # Cleared in the book too, so it is ticked even if this server stops here.
                {"account_id": id, "value": body.amount, "reconcile": "c"},
                {"account_id": body.account_id, "value": other},
            ],
        },
    )
    drafts.mark(user.email, id, {split["id"]: True for split in made["splits"] if split["account_id"] == id})
    return await _view(read, drafts.get(id))


@router.post("/accounts/{id}/reconcile/finish")
async def finish(user: Editor, read: Read, write: Write, db: Db, id: Guid, body: Finish):
    drafts = ReconcileDrafts(db)
    draft = drafts.get(id, body.version)
    view = await _view(read, draft)
    ticked = sorted(item["split_id"] for item in view["items"] if item["cleared"])
    # If an earlier answer was lost, nothing is left to tick. That is a request of its own,
    # and the engine answers it by confirming that the statement is done.
    seen = sha256(repr(ticked).encode()).hexdigest()[:8]
    result = await write(
        user,
        "reconcile.finish",
        {
            "id": id,
            "request_id": f"reconcile-{body.version}-{seen}",
            "statement_date": draft["statement_date"],
            "ending_balance": draft["ending_balance"],
            "split_ids": ticked,
        },
        timeout=300,
    )
    drafts.finished(id, draft["started_at"])
    return result


@router.get("/accounts/{id}/reconciliations")
async def history(user: Viewer, read: Read, db: Db, id: Guid):
    """Every reconciliation the book knows of, newest first, with who did it if it was here."""
    past = await read("reconcile.history", id=id)
    info = await read("reconcile.info", id=id)
    done = {}
    for row in db.audit(op="reconcile.finish", object_id=id, limit=1000)["items"]:
        if row["outcome"] == "ok":
            done.setdefault(row["after"]["statement_date"], row)
    for item in past["items"]:
        row = done.get(item["statement_date"])
        item |= {
            "by": row["email"] if row else None,
            "at": row["at"] if row else None,
            "ending_balance": row["after"]["ending_balance"] if row else None,
        }
    return {**past, "last_date": info["last_date"], "version": info["version"]}


@router.post("/accounts/{id}/reconciliations/undo")
async def undo(user: Admin, read: Read, write: Write, id: Guid, body: Undo):
    if not body.confirm:
        past = (await read("reconcile.history", id=id))["items"]
        count = next((item["count"] for item in past if item["statement_date"] == body.statement_date), 0)
        what = "1 transaction goes" if count == 1 else f"{count} transactions go"
        raise ApiError(
            "conflict",
            f"This takes back everything reconciled with the statement date {body.statement_date}. {what} back to "
            "cleared. If you reconciled more than once with that date, all of it is taken back together. The account "
            "no longer matches the statement until you reconcile it again. Confirm to continue.",
            "confirm",
        )
    args = {"id": id, "statement_date": body.statement_date, "version": body.version}
    return await write(user, "reconcile.undo", args, read="reconcile.info", timeout=300)
