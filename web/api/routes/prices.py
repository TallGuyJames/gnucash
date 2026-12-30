from typing import Annotated

from fastapi import APIRouter, Path
from pydantic import Field

from ..auth import Editor, Viewer
from ..deps import (
    Amount, Body, Commodity, Currency, Cursor, Day, Guid, Limit, Name, Read, RequestId, Text, Version, VersionQuery,
    Write,
)

router = APIRouter()

# NAMESPACE::SYMBOL, and a symbol can hold a slash.
SecurityId = Annotated[str, Path(max_length=200, pattern=r"^[^\x00-\x1f]+::[^\x00-\x1f]+$")]


class NewSecurity(Body):
    request_id: RequestId | None = None
    symbol: Annotated[Name, Field(max_length=100)]
    exchange: Annotated[Name, Field(max_length=100)] = "OTHER"
    name: Name
    code: Text = ""
    places: Annotated[int, Field(ge=0, le=9)] = 4


class SecurityChange(Body):
    """Only the fields that are sent are changed."""

    version: Version
    name: Name = None
    code: Text = None


class NewPrice(Body):
    request_id: RequestId | None = None
    commodity: Commodity
    currency: Currency
    date: Day
    price: Amount


@router.get("/securities")
async def securities(user: Viewer, read: Read):
    return await read("securities.list")


@router.post("/securities", status_code=201)
async def create_security(user: Editor, write: Write, body: NewSecurity):
    return await write(user, "securities.create", body.model_dump(exclude_unset=True))


@router.get("/securities/{id:path}")
async def security(user: Viewer, read: Read, id: SecurityId):
    return await read("securities.get", id=id)


@router.patch("/securities/{id:path}")
async def update_security(user: Editor, write: Write, id: SecurityId, body: SecurityChange):
    args = {"id": id, **body.model_dump(exclude_unset=True)}
    return await write(user, "securities.update", args, read="securities.get")


@router.get("/prices")
async def prices(
    user: Viewer,
    read: Read,
    commodity: Commodity | None = None,
    currency: Currency | None = None,
    limit: Limit = 100,
    cursor: Cursor = None,
):
    return await read("prices.list", commodity=commodity, currency=currency, limit=limit, cursor=cursor)


@router.get("/prices/latest")
async def latest(user: Viewer, read: Read, commodity: Commodity, currency: Currency | None = None):
    return await read("prices.latest", commodity=commodity, currency=currency)


@router.post("/prices", status_code=201)
async def add(user: Editor, write: Write, body: NewPrice):
    return await write(user, "prices.add", body.model_dump(exclude_unset=True))


@router.delete("/prices/{id}")
async def delete(user: Editor, write: Write, id: Guid, version: VersionQuery):
    args = {"id": id, "version": version}
    return await write(user, "prices.delete", args, read="prices.get", deletes=True)
