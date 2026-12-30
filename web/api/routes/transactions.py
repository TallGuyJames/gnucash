from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import Field

from ..auth import Editor, Viewer
from ..deps import Amount, Body, Currency, Cursor, Day, Guid, Limit, Read, RequestId, Text, Version, VersionQuery, Write

router = APIRouter()


class SplitInput(Body):
    id: Guid | None = None
    account_id: Guid
    memo: Text = ""
    action: Text = ""
    value: Amount
    amount: Amount | None = None
    reconcile: Annotated[str, Field(pattern=r"^[ncyfv]$")] | None = None


class TransactionFields(Body):
    date: Day
    num: Text = ""
    description: Text = ""
    notes: Text = ""
    currency: Currency
    splits: Annotated[list[SplitInput], Field(min_length=1, max_length=500)]


class NewTransaction(TransactionFields):
    request_id: RequestId | None = None


class TransactionChange(TransactionFields):
    version: Version


class Void(Body):
    version: Version
    reason: Annotated[Text, Field(min_length=1)]


class Unvoid(Body):
    version: Version


@router.post("/transactions", status_code=201)
async def create(user: Editor, write: Write, body: NewTransaction):
    return await write(user, "transactions.create", body.model_dump())


@router.get("/transactions/{id}")
async def get(user: Viewer, read: Read, id: Guid):
    return await read("transactions.get", id=id)


@router.put("/transactions/{id}")
async def update(user: Editor, write: Write, id: Guid, body: TransactionChange):
    """Replaces every field, including the list of splits."""
    return await write(user, "transactions.update", {"id": id, **body.model_dump()}, read="transactions.get")


@router.post("/transactions/{id}/void")
async def void(user: Editor, write: Write, id: Guid, body: Void):
    return await write(user, "transactions.void", {"id": id, **body.model_dump()}, read="transactions.get")


@router.post("/transactions/{id}/unvoid")
async def unvoid(user: Editor, write: Write, id: Guid, body: Unvoid):
    return await write(user, "transactions.unvoid", {"id": id, **body.model_dump()}, read="transactions.get")


@router.delete("/transactions/{id}")
async def delete(user: Editor, write: Write, id: Guid, version: VersionQuery):
    args = {"id": id, "version": version}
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
        "transactions.search",
        text=text,
        account_id=account_id,
        date_from=date_from,
        date_to=date_to,
        amount_min=amount_min,
        amount_max=amount_max,
        limit=limit,
        cursor=cursor,
    )
