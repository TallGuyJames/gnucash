"""First-run setup, and the settings kept in the book itself."""

from typing import Annotated

from fastapi import APIRouter
from pydantic import Field

from ..auth import Admin, Viewer
from ..deps import Amount, Body, Currency, Day, Guid, Read, RequestId, Text, Version, Write

router = APIRouter()


class Chart(Body):
    request_id: RequestId | None = None
    chart: Annotated[str, Field(min_length=1, max_length=200)]
    currency: Currency = None


class Balance(Body):
    account_id: Guid
    amount: Amount


class OpeningBalances(Body):
    request_id: RequestId | None = None
    date: Day
    balances: Annotated[list[Balance], Field(min_length=1, max_length=1000)]


class Company(Body):
    name: Text = None
    address: Text = None
    contact: Text = None
    phone: Text = None
    fax: Text = None
    email: Text = None
    website: Text = None
    tax_id: Text = None


class SettingsChange(Body):
    """Only the fields that are sent are changed, inside `company` too."""

    version: Version
    company: Company = None
    fiscal_year_start: Annotated[str, Field(pattern=r"^[0-9]{2}-[0-9]{2}$")] = None
    closed_through: Day | None = None  # null opens every period again
    default_printed_note: Text = None


@router.get("/setup/charts")
async def charts(user: Admin, read: Read):
    return await read("setup.charts")


@router.post("/setup/chart", status_code=201)
async def apply_chart(user: Admin, write: Write, body: Chart):
    args = body.model_dump(exclude_unset=True, exclude={"request_id"})
    return await write(user, "setup.apply_chart", args, request_id=body.request_id)


@router.post("/setup/opening_balances", status_code=201)
async def opening_balances(user: Admin, write: Write, body: OpeningBalances):
    return await write(user, "setup.opening_balances", body.model_dump(exclude_unset=True))


@router.get("/settings")
async def settings(user: Viewer, read: Read):
    return await read("book.settings")


@router.patch("/settings")
async def update_settings(user: Admin, write: Write, body: SettingsChange):
    return await write(user, "book.update_settings", body.model_dump(exclude_unset=True), read="book.settings")
