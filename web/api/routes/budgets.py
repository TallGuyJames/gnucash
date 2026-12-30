from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import Field

from ..auth import Editor, Viewer
from ..deps import Amount, Body, Day, Guid, Name, Read, RequestId, Text, Version, VersionQuery, Write

router = APIRouter(prefix="/budgets")

Frequency = Literal["monthly", "quarterly", "yearly"]
Periods = Annotated[int, Field(ge=1, le=60)]


class NewBudget(Body):
    request_id: RequestId | None = None
    name: Name
    description: Text = ""
    frequency: Frequency = "monthly"
    start_date: Day
    periods: Periods = 12


class BudgetChange(Body):
    """Only the fields that are sent are changed."""

    version: Version
    name: Name = None
    description: Text = None
    frequency: Frequency = None
    start_date: Day = None
    periods: Periods = None


class Copy(Body):
    request_id: RequestId | None = None
    name: Name


class BudgetAmount(Body):
    account_id: Guid
    period: Annotated[int, Field(ge=0)]  # Counted from 0.
    amount: Amount | None  # None clears it.


class Amounts(Body):
    version: Version
    amounts: Annotated[list[BudgetAmount], Field(min_length=1, max_length=5000)]


class Fill(Body):
    version: Version
    from_date: Day | None = None
    account_ids: Annotated[list[Guid], Field(min_length=1, max_length=1000)] | None = None


@router.get("")
async def everything(user: Viewer, read: Read):
    return await read("budgets.list")


@router.post("", status_code=201)
async def create(user: Editor, write: Write, body: NewBudget):
    return await write(user, "budgets.create", body.model_dump(exclude_unset=True))


@router.get("/{id}")
async def get(user: Viewer, read: Read, id: Guid):
    return await read("budgets.get", id=id)


@router.get("/{id}/report")
async def report(user: Viewer, read: Read, id: Guid):
    return await read("budgets.report", id=id)


@router.post("/{id}/copy", status_code=201)
async def copy(user: Editor, write: Write, id: Guid, body: Copy):
    return await write(user, "budgets.copy", {"id": id, **body.model_dump(exclude_unset=True)})


async def _change(user, write, id: str, verb: str, body: Body):
    args = {"id": id, **body.model_dump(exclude_unset=True)}
    return await write(user, f"budgets.{verb}", args, read="budgets.get")


@router.patch("/{id}")
async def update(user: Editor, write: Write, id: Guid, body: BudgetChange):
    return await _change(user, write, id, "update", body)


@router.put("/{id}/amounts")
async def set_amounts(user: Editor, write: Write, id: Guid, body: Amounts):
    return await _change(user, write, id, "set_amounts", body)


@router.post("/{id}/fill")
async def fill(user: Editor, write: Write, id: Guid, body: Fill):
    """Replace amounts with what happened in the periods from `from_date`."""
    return await _change(user, write, id, "fill", body)


@router.delete("/{id}")
async def delete(user: Editor, write: Write, id: Guid, version: VersionQuery):
    args = {"id": id, "version": version}
    return await write(user, "budgets.delete", args, read="budgets.get", deletes=True)
