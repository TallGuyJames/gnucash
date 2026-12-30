"""Invoices and bills, including credit notes. Both work alike."""

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from pydantic import Field

from ..auth import Editor, Viewer
from ..deps import (
    Amount, Body, Cursor, Day, Guid, Limit, Name, Read, RequestId, Text, Version, VersionQuery, Write,
)  # fmt: skip

router = APIRouter()

TOTAL_LABEL = '<td class="total-label-cell" rowspan="1" colspan="1">'

Derived = Annotated[str | None, Field(exclude=True)]


class Line(Body):
    """A line that was fetched can be sent back as it is."""

    id: Guid | None = None
    date: Day = None
    description: Text = None
    action: Text = None
    notes: Text = None
    account_id: Guid = None
    quantity: Amount = None
    price: Amount = None
    taxable: bool = None
    tax_table_id: Guid | None = None
    tax_included: bool = None
    discount: Amount = None
    discount_type: Literal["percent", "amount"] = None
    discount_how: Literal["before_tax", "same_time", "after_tax"] = None
    account_name: Derived = None
    tax_table_name: Derived = None
    subtotal: Derived = None
    tax: Derived = None


Lines = Annotated[list[Line], Field(max_length=500)]


class NewDocument(Body):
    request_id: RequestId | None = None
    owner_id: Guid
    credit_note: bool = False
    number: Name = None
    date_opened: Day = None
    terms_id: Guid | None = None  # Left out: the terms of the customer or vendor.
    reference: Text = ""
    notes: Text = ""
    lines: Lines = []


class DocumentChange(Body):
    """Only the fields that are sent are changed. `lines`, when sent, is the whole new list."""

    version: Version
    number: Name = None
    date_opened: Day = None
    terms_id: Guid | None = None
    reference: Text = None
    notes: Text = None
    lines: Lines = None


class Duplicate(Body):
    request_id: RequestId | None = None
    credit_note: bool = None
    date_opened: Day = None


class Post(Body):
    version: Version
    date: Day
    due_date: Day | None = None
    account_id: Guid | None = None
    memo: Text = ""
    apply_credit: bool = False


class Unpost(Body):
    version: Version
    confirm_reconciled: bool = False


class ApplyCredit(Body):
    credit_ids: Annotated[list[Guid], Field(min_length=1, max_length=500)] | None = None


def _add(group: str, name: str) -> None:
    async def change(user, write, id: str, verb: str, body: Body):
        args = {"id": id, **body.model_dump(exclude_unset=True)}
        return await write(user, f"{group}.{verb}", args, read=f"{group}.get")

    @router.get(f"/{group}")
    async def list_documents(
        user: Viewer,
        read: Read,
        text: Annotated[str | None, Query(max_length=200)] = None,
        status: Literal["draft", "open", "partly_paid", "paid", "overdue", "credit"] | None = None,
        owner_id: Guid | None = None,
        credit_note: bool | None = None,
        date_from: Day | None = None,
        date_to: Day | None = None,
        limit: Limit = 100,
        cursor: Cursor = None,
    ):
        return await read(
            f"{group}.list", text=text, status=status, owner_id=owner_id, credit_note=credit_note,
            date_from=date_from, date_to=date_to, limit=limit, cursor=cursor,
        )  # fmt: skip

    # Before /{id}, which would otherwise take this address.
    @router.get(f"/{group}/{{id}}.pdf")
    async def pdf(user: Viewer, read: Read, request: Request, id: Guid):
        document = await read(f"{group}.get", id=id)
        title = "Credit note" if document["credit_note"] else name.capitalize()
        html = await request.app.state.reports.html(
            "invoice", {"invoice": id, "title": title, "notes": "", "show_invoice_notes": bool(document["notes"])}
        )
        if document["credit_note"]:  # The report's words would ask the customer to pay it.
            html = html.replace(f"{TOTAL_LABEL}Amount Due<", f"{TOTAL_LABEL}Credit left<")
        # Numbers can hold any text, so only plain characters go into the file name.
        number = "".join(ch for ch in document["number"] if ch.isascii() and (ch.isalnum() or ch in "-_"))
        return Response(
            await request.app.state.reports.pdf(html),
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{name}-{number or id}.pdf"'},
        )

    @router.get(f"/{group}/{{id}}")
    async def get(user: Viewer, read: Read, id: Guid):
        return await read(f"{group}.get", id=id)

    @router.post(f"/{group}", status_code=201)
    async def create(user: Editor, write: Write, body: NewDocument):
        return await write(user, f"{group}.create", body.model_dump(exclude_unset=True))

    @router.patch(f"/{group}/{{id}}")
    async def update(user: Editor, write: Write, id: Guid, body: DocumentChange):
        return await change(user, write, id, "update", body)

    @router.delete(f"/{group}/{{id}}")
    async def delete(user: Editor, write: Write, id: Guid, version: VersionQuery):
        args = {"id": id, "version": version}
        return await write(user, f"{group}.delete", args, read=f"{group}.get", deletes=True)

    @router.post(f"/{group}/{{id}}/duplicate", status_code=201)
    async def duplicate(user: Editor, write: Write, id: Guid, body: Duplicate):
        return await write(user, f"{group}.duplicate", {"id": id, **body.model_dump(exclude_unset=True)})

    @router.post(f"/{group}/{{id}}/post")
    async def post(user: Editor, write: Write, id: Guid, body: Post):
        return await change(user, write, id, "post", body)

    @router.post(f"/{group}/{{id}}/unpost")
    async def unpost(user: Editor, write: Write, id: Guid, body: Unpost):
        return await change(user, write, id, "unpost", body)

    @router.post(f"/{group}/{{id}}/apply_credit")
    async def apply_credit(user: Editor, write: Write, id: Guid, body: ApplyCredit):
        return await change(user, write, id, "apply_credit", body)


_add("invoices", "invoice")
_add("bills", "bill")
