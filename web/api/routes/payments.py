"""Money received from customers and paid to vendors, refunds, and uses of credit notes."""

from typing import Annotated

from fastapi import APIRouter
from pydantic import Field

from ..auth import Editor, Viewer
from ..deps import (
    Amount, Body, Cursor, Day, Guid, Limit, Read, RequestId, Text, Version, VersionQuery, Write,
)  # fmt: skip

router = APIRouter(prefix="/payments")


class Paid(Body):
    id: Guid
    amount: Amount | None = None


class NewPayment(Body):
    request_id: RequestId | None = None
    owner_id: Guid
    date: Day
    amount: Amount
    account_id: Guid
    documents: Annotated[list[Paid], Field(max_length=500)] = []
    posted_account_id: Guid | None = None
    refund: bool = False
    transfer_amount: Amount | None = None
    memo: Text = ""
    number: Text = ""


class Unapply(Body):
    version: Version
    document_id: Guid


@router.get("")
async def list_payments(
    user: Viewer,
    read: Read,
    owner_id: Guid | None = None,
    date_from: Day | None = None,
    date_to: Day | None = None,
    limit: Limit = 100,
    cursor: Cursor = None,
):
    return await read(
        "payments.list", owner_id=owner_id, date_from=date_from, date_to=date_to, limit=limit, cursor=cursor
    )


@router.get("/{id}")
async def get(user: Viewer, read: Read, id: Guid):
    return await read("payments.get", id=id)


@router.post("", status_code=201)
async def create(user: Editor, write: Write, body: NewPayment):
    return await write(user, "payments.create", body.model_dump(exclude_unset=True))


@router.post("/{id}/unapply")
async def unapply(user: Editor, write: Write, id: Guid, body: Unapply):
    return await write(user, "payments.unapply", {"id": id, **body.model_dump()}, read="payments.get")


@router.delete("/{id}")
async def delete(user: Editor, write: Write, id: Guid, version: VersionQuery, confirm_reconciled: bool = False):
    args = {"id": id, "version": version, "confirm_reconciled": confirm_reconciled}
    return await write(user, "payments.delete", args, read="payments.get", deletes=True)
