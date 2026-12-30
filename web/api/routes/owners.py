"""Customers and vendors, with the billing terms and tax tables they use."""

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import Field

from ..auth import Editor, Viewer
from ..deps import (
    Amount, Body, Currency, Cursor, Day, Guid, Limit, Name, Read, RequestId, Text, Version, Write,
)  # fmt: skip

router = APIRouter()


class Address(Body):
    name: Text = None
    line1: Text = None
    line2: Text = None
    line3: Text = None
    line4: Text = None
    phone: Text = None
    fax: Text = None
    email: Text = None


class VendorFields(Body):
    number: Text = None
    currency: Currency = None
    address: Address = None
    notes: Text = None
    active: bool = None
    # For these three, null means none, or the default.
    terms_id: Guid | None = None
    tax_table_id: Guid | None = None
    tax_included: bool | None = None


class CustomerFields(VendorFields):
    shipping_address: Address = None
    discount: Amount = None
    credit_limit: Amount = None


class New(Body):
    request_id: RequestId | None = None
    name: Name


class Change(Body):
    """Only the fields that are sent are changed, inside an address too."""

    version: Version
    name: Name = None


class NewCustomer(New, CustomerFields):
    pass


class CustomerChange(Change, CustomerFields):
    pass


class NewVendor(New, VendorFields):
    pass


class VendorChange(Change, VendorFields):
    pass


class TermsFields(Body):
    description: Text = None
    type: Literal["days", "day_of_month"] = None
    due_days: Annotated[int, Field(ge=0, le=3650)] = None
    discount_days: Annotated[int, Field(ge=0, le=3650)] = None
    discount: Amount = None
    cutoff: Annotated[int, Field(ge=-31, le=31)] = None


class NewTerms(New, TermsFields):
    pass


class TermsChange(Change, TermsFields):
    pass


class TaxEntry(Body):
    account_id: Guid
    account_name: Annotated[str | None, Field(exclude=True)] = None
    type: Literal["percent", "amount"] = "percent"
    amount: Amount


Entries = Annotated[list[TaxEntry], Field(min_length=1, max_length=20)]


class NewTaxTable(New):
    entries: Entries


class TaxTableChange(Change):
    entries: Entries = None


def _add_common(group: str, new: type[Body], change: type[Body]) -> None:
    """Get, create and update, which work alike for everything here."""

    @router.get(f"/{group}/{{id}}")
    async def get(user: Viewer, read: Read, id: Guid):
        return await read(f"{group}.get", id=id)

    @router.post(f"/{group}", status_code=201)
    async def create(user: Editor, write: Write, body: new):
        return await write(user, f"{group}.create", body.model_dump(exclude_unset=True))

    @router.patch(f"/{group}/{{id}}")
    async def update(user: Editor, write: Write, id: Guid, body: change):
        args = {"id": id, **body.model_dump(exclude_unset=True)}
        return await write(user, f"{group}.update", args, read=f"{group}.get")


def _add_owner(group: str) -> None:
    @router.get(f"/{group}")
    async def list_owners(
        user: Viewer,
        read: Read,
        text: Annotated[str | None, Query(max_length=200)] = None,
        active: bool | None = None,
        limit: Limit = 100,
        cursor: Cursor = None,
    ):
        return await read(f"{group}.list", text=text, active=active, limit=limit, cursor=cursor)

    # Before /{id}, which would otherwise take this address.
    @router.get(f"/{group}/aging")
    async def aging(
        user: Viewer,
        read: Read,
        date: Day | None = None,
        based_on: Literal["due", "posted"] = "due",
        owner_id: Guid | None = None,
    ):
        return await read(f"{group}.aging", date=date, based_on=based_on, owner_id=owner_id)

    @router.get(f"/{group}/{{id}}/open_items")
    async def open_items(user: Viewer, read: Read, id: Guid):
        return await read(f"{group}.open_items", id=id)

    @router.get(f"/{group}/{{id}}/activity")
    async def activity(user: Viewer, read: Read, id: Guid, limit: Limit = 100, cursor: Cursor = None):
        return await read(f"{group}.activity", id=id, limit=limit, cursor=cursor)

    @router.get(f"/{group}/{{id}}/direct")
    async def direct(user: Viewer, read: Read, id: Guid, limit: Limit = 100, cursor: Cursor = None):
        return await read(f"{group}.direct", id=id, limit=limit, cursor=cursor)


for _group, _new, _change in (("customers", NewCustomer, CustomerChange), ("vendors", NewVendor, VendorChange)):
    _add_owner(_group)
    _add_common(_group, _new, _change)


@router.get("/terms")
async def list_terms(user: Viewer, read: Read):
    return await read("terms.list")


@router.get("/terms/{id}/due_date")
async def due_date(user: Viewer, read: Read, id: Guid, date: Day):
    return await read("terms.due_date", id=id, date=date)


@router.get("/tax_tables")
async def list_tax_tables(user: Viewer, read: Read):
    return await read("tax_tables.list")


_add_common("terms", NewTerms, TermsChange)
_add_common("tax_tables", NewTaxTable, TaxTableChange)
