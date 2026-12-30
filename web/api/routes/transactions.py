from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import Field

from ..auth import Editor, Viewer
from ..deps import Amount, Body, Currency, Cursor, Day, Guid, Limit, Read, RequestId, Text, Version, VersionQuery, Write

router = APIRouter()


class SplitInput(Body):
    """A split that was fetched can be sent back as it is."""

    id: Guid | None = None
    account_id: Guid
    account_name: Annotated[str | None, Field(exclude=True)] = None
    memo: Text = ""
    action: Text = ""
    value: Amount
    amount: Amount | None = None
    reconcile: Annotated[str, Field(pattern=r"^[ncyfv]$")] = None


Splits = Annotated[list[SplitInput], Field(min_length=1, max_length=1000)]


class NewTransaction(Body):
    request_id: RequestId | None = None
    date: Day
    num: Text = ""
    description: Text = ""
    notes: Text = ""
    currency: Currency = None
    splits: Splits


class TransactionChange(Body):
    """Only the fields that are sent are changed. `splits`, when sent, is the whole new list."""

    version: Version
    date: Day = None
    num: Text = None
    description: Text = None
    notes: Text = None
    splits: Splits = None
    confirm_reconciled: bool = False


class Void(Body):
    version: Version
    reason: Annotated[Text, Field(min_length=1)]
    confirm_reconciled: bool = False


class Unvoid(Body):
    version: Version


@router.post("/transactions", status_code=201)
async def create(user: Editor, write: Write, body: NewTransaction):
    return await write(user, "transactions.create", body.model_dump(exclude_unset=True))


@router.get("/transactions/{id}")
async def get(user: Viewer, read: Read, id: Guid):
    return await read("transactions.get", id=id)


async def _change(user, write, id: str, verb: str, body: Body):
    args = {"id": id, **body.model_dump(exclude_unset=True)}
    return await write(user, f"transactions.{verb}", args, read="transactions.get")


@router.patch("/transactions/{id}")
async def update(user: Editor, write: Write, id: Guid, body: TransactionChange):
    return await _change(user, write, id, "update", body)


@router.post("/transactions/{id}/void")
async def void(user: Editor, write: Write, id: Guid, body: Void):
    return await _change(user, write, id, "void", body)


@router.post("/transactions/{id}/unvoid")
async def unvoid(user: Editor, write: Write, id: Guid, body: Unvoid):
    return await _change(user, write, id, "unvoid", body)


@router.delete("/transactions/{id}")
async def delete(
    user: Editor, write: Write, id: Guid, version: VersionQuery, confirm_reconciled: bool = False
):
    args = {"id": id, "version": version, "confirm_reconciled": confirm_reconciled}
    return await write(user, "transactions.delete", args, read="transactions.get", deletes=True)


@router.get("/search")
async def search(
    user: Viewer,
    read: Read,
    text: Annotated[str | None, Query(max_length=200)] = None,
    account_id: Guid | None = None,
    date_from: Day | None = None,
    date_to: Day | None = None,
    amount_min: Amount | None = None,
    amount_max: Amount | None = None,
    limit: Limit = 50,
    cursor: Cursor = None,
):
    return await read(
        "transactions.list",
        text=text,
        account_id=account_id,
        date_from=date_from,
        date_to=date_to,
        amount_min=amount_min,
        amount_max=amount_max,
        limit=limit,
        cursor=cursor,
    )
