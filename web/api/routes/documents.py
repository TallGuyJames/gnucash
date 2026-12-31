"""Invoices and bills, including credit notes. Both work alike. And quotes, which are never posted."""

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from pydantic import Field

from ..auth import Editor, Viewer
from ..deps import (
    Amount, Body, Cursor, Day, Db, Guid, Limit, Name, Read, RequestId, Text, Version, VersionQuery, Write,
)  # fmt: skip
from ..printable import page

router = APIRouter()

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
    notes: Text = ""  # Our own. Never printed.
    printed_note: Text = ""  # The customer sees this on the PDF. Left out: the default in settings.
    lines: Lines = []


class DocumentChange(Body):
    """Only the fields that are sent are changed. `lines`, when sent, is the whole new list."""

    version: Version
    number: Name = None
    date_opened: Day = None
    terms_id: Guid | None = None
    reference: Text = None
    notes: Text = None
    printed_note: Text = None
    lines: Lines = None


Intro = Annotated[str, Field(max_length=10000, pattern=r"^[^\x00-\x08\x0b\x0c\x0e-\x1f]*$")]


class NewQuote(Body):
    request_id: RequestId | None = None
    owner_id: Guid
    number: Name = None
    date_opened: Day = None
    valid_until: Day | None = None
    terms_id: Guid | None = None
    reference: Text = ""
    notes: Text = ""  # Our own. Never printed.
    intro: Intro = ""  # Printed above the prices.
    printed_note: Text = ""  # Printed below them.
    lines: Lines = []


class QuoteChange(DocumentChange):
    valid_until: Day | None = None
    intro: Intro = None


class Answer(Body):
    version: Version
    answer: Literal["open", "accepted", "declined"]


class QuoteCopy(Body):
    request_id: RequestId | None = None
    date_opened: Day = None


class QuoteInvoice(QuoteCopy):
    version: Version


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


async def change(user, write, group: str, id: str, verb: str, body: Body):
    args = {"id": id, **body.model_dump(exclude_unset=True)}
    return await write(user, f"{group}.{verb}", args, read=f"{group}.get")


def _add_reading(group: str, name: str, statuses) -> None:
    @router.get(f"/{group}")
    async def list_documents(
        user: Viewer,
        read: Read,
        text: Annotated[str | None, Query(max_length=200)] = None,
        status: statuses | None = None,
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
    async def pdf(user: Viewer, read: Read, db: Db, request: Request, id: Guid):
        data = await read(f"{group}.print_data", id=id)
        logo = db.logo()
        # Numbers can hold any text, so only plain characters go into the file name.
        number = "".join(ch for ch in data["document"]["number"] if ch.isascii() and (ch.isalnum() or ch in "-_"))
        return Response(
            await request.app.state.reports.pdf(page(data, bool(logo)), logo["png"] if logo else b""),
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{name}-{number or id}.pdf"'},
        )

    @router.get(f"/{group}/{{id}}")
    async def get(user: Viewer, read: Read, id: Guid):
        return await read(f"{group}.get", id=id)

    @router.delete(f"/{group}/{{id}}")
    async def delete(user: Editor, write: Write, id: Guid, version: VersionQuery):
        args = {"id": id, "version": version}
        return await write(user, f"{group}.delete", args, read=f"{group}.get", deletes=True)


def _add(group: str) -> None:
    @router.post(f"/{group}", status_code=201)
    async def create(user: Editor, write: Write, body: NewDocument):
        return await write(user, f"{group}.create", body.model_dump(exclude_unset=True))

    @router.patch(f"/{group}/{{id}}")
    async def update(user: Editor, write: Write, id: Guid, body: DocumentChange):
        return await change(user, write, group, id, "update", body)

    @router.post(f"/{group}/{{id}}/duplicate", status_code=201)
    async def duplicate(user: Editor, write: Write, id: Guid, body: Duplicate):
        return await write(user, f"{group}.duplicate", {"id": id, **body.model_dump(exclude_unset=True)})

    @router.post(f"/{group}/{{id}}/post")
    async def post(user: Editor, write: Write, id: Guid, body: Post):
        return await change(user, write, group, id, "post", body)

    @router.post(f"/{group}/{{id}}/unpost")
    async def unpost(user: Editor, write: Write, id: Guid, body: Unpost):
        return await change(user, write, group, id, "unpost", body)

    @router.post(f"/{group}/{{id}}/apply_credit")
    async def apply_credit(user: Editor, write: Write, id: Guid, body: ApplyCredit):
        return await change(user, write, group, id, "apply_credit", body)


Statuses = Literal["draft", "open", "partly_paid", "paid", "overdue", "credit"]
_add_reading("invoices", "invoice", Statuses)
_add("invoices")
_add_reading("bills", "bill", Statuses)
_add("bills")
_add_reading("quotes", "quote", Literal["open", "accepted", "declined", "expired"])


@router.post("/quotes", status_code=201)
async def create_quote(user: Editor, write: Write, body: NewQuote):
    return await write(user, "quotes.create", body.model_dump(exclude_unset=True))


@router.patch("/quotes/{id}")
async def update_quote(user: Editor, write: Write, id: Guid, body: QuoteChange):
    return await change(user, write, "quotes", id, "update", body)


@router.post("/quotes/{id}/answer")
async def answer_quote(user: Editor, write: Write, id: Guid, body: Answer):
    return await change(user, write, "quotes", id, "answer", body)


@router.post("/quotes/{id}/duplicate", status_code=201)
async def duplicate_quote(user: Editor, write: Write, id: Guid, body: QuoteCopy):
    return await write(user, "quotes.duplicate", {"id": id, **body.model_dump(exclude_unset=True)})


@router.post("/quotes/{id}/invoice", status_code=201)
async def invoice_quote(user: Editor, write: Write, id: Guid, body: QuoteInvoice):
    """A draft invoice with the same lines."""
    return await write(user, "quotes.invoice", {"id": id, **body.model_dump(exclude_unset=True)})
