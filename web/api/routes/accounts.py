from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import Field

from ..auth import Editor, Viewer
from ..deps import Body, Commodity, Cursor, Day, Guid, Limit, Name, Read, RequestId, Text, Version, VersionQuery, Write

router = APIRouter(prefix="/accounts")

AccountType = Annotated[str, Field(pattern=r"^[A-Z]{1,20}$")]  # The engine knows which exist.


class NewAccount(Body):
    request_id: RequestId | None = None
    name: Name
    type: AccountType
    parent_id: Guid | None = None
    currency: Commodity = None  # Left out: the same as the parent, or the book.
    code: Text = ""
    description: Text = ""
    placeholder: bool = False
    hidden: bool = False


class AccountChange(Body):
    """Only the fields that are sent are changed."""

    version: Version
    name: Name = None
    type: AccountType = None
    parent_id: Guid | None = None
    currency: Commodity = None
    code: Text = None
    description: Text = None
    placeholder: bool = None
    hidden: bool = None


@router.get("")
async def tree(user: Viewer, read: Read):
    return await read("accounts.list")


@router.post("", status_code=201)
async def create(user: Editor, write: Write, body: NewAccount):
    return await write(user, "accounts.create", body.model_dump(exclude_unset=True))


@router.get("/{id}")
async def get(user: Viewer, read: Read, id: Guid):
    return await read("accounts.get", id=id)


@router.patch("/{id}")
async def update(user: Editor, write: Write, id: Guid, body: AccountChange):
    args = {"id": id, **body.model_dump(exclude_unset=True)}
    return await write(user, "accounts.update", args, read="accounts.get")


@router.delete("/{id}")
async def delete(user: Editor, write: Write, id: Guid, version: VersionQuery):
    args = {"id": id, "version": version}
    return await write(user, "accounts.delete", args, read="accounts.get", deletes=True)


@router.get("/{id}/register")
async def register(
    user: Viewer,
    read: Read,
    id: Guid,
    date_from: Day | None = None,
    date_to: Day | None = None,
    limit: Limit = 100,
    cursor: Cursor = None,
    order: Literal["asc", "desc"] = "desc",
):
    return await read(
        "accounts.register",
        account_id=id,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        cursor=cursor,
        order=order,
    )
