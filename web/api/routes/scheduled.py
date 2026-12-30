from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import Field

from ..auth import Editor, Viewer
from ..deps import Amount, Body, Currency, Day, Guid, Name, Read, RequestId, Text, Version, VersionQuery, Write

router = APIRouter(prefix="/scheduled")

Frequency = Literal["once", "daily", "weekly", "twice_monthly", "monthly", "end_of_month", "quarterly", "yearly"]
Weekend = Literal["keep", "before", "after"]
Days = Annotated[list[int], Field(min_length=2, max_length=2)]  # 31 stands for the last day.
Times = Annotated[int, Field(ge=1, le=9999)]
Ahead = Annotated[int, Field(ge=0, le=365)]


class TemplateSplit(Body):
    """A split that was fetched can be sent back as it is."""

    account_id: Guid
    account_name: Annotated[str | None, Field(exclude=True)] = None
    memo: Text = ""
    action: Text = ""
    value: Amount


Splits = Annotated[list[TemplateSplit], Field(min_length=2, max_length=1000)]


class NewScheduled(Body):
    request_id: RequestId | None = None
    name: Name
    frequency: Frequency
    interval: Annotated[int, Field(ge=1, le=99)] = 1
    days: Days | None = None
    weekend: Weekend = "keep"
    start_date: Day
    end_date: Day | None = None
    count: Times | None = None
    enabled: bool = True
    auto_create: bool = False
    create_days_before: Ahead = 0
    remind_days_before: Ahead = 0
    description: Text = ""
    num: Text = ""
    notes: Text = ""
    currency: Currency | None = None
    splits: Splits


class ScheduledChange(Body):
    """Only the fields that are sent are changed."""

    version: Version
    name: Name = None
    frequency: Frequency = None
    interval: Annotated[int, Field(ge=1, le=99)] = None
    days: Days | None = None
    weekend: Weekend = None
    start_date: Day = None
    end_date: Day | None = None
    count: Times | None = None
    enabled: bool = None
    auto_create: bool = None
    create_days_before: Ahead = None
    remind_days_before: Ahead = None
    description: Text = None
    num: Text = None
    notes: Text = None
    currency: Currency = None
    splits: Splits = None


class Choice(Body):
    scheduled_id: Guid
    date: Day
    action: Literal["post", "skip"]


class Choices(Body):
    request_id: RequestId | None = None
    items: Annotated[list[Choice], Field(min_length=1, max_length=1000)]


@router.get("")
async def everything(user: Viewer, read: Read):
    return await read("scheduled.list")


@router.post("", status_code=201)
async def create(user: Editor, write: Write, body: NewScheduled):
    return await write(user, "scheduled.create", body.model_dump(exclude_unset=True))


@router.get("/due")
async def due(user: Viewer, read: Read):
    return await read("scheduled.due")


@router.get("/upcoming")
async def upcoming(user: Viewer, read: Read, days: Annotated[int, Query(ge=0, le=366)] = 30):
    return await read("scheduled.upcoming", days=days)


@router.get("/preview")
async def preview(
    user: Viewer,
    read: Read,
    frequency: Frequency,
    start_date: Day,
    interval: Annotated[int, Query(ge=1, le=99)] = 1,
    days: Annotated[list[int] | None, Query(min_length=2, max_length=2)] = None,
    weekend: Weekend = "keep",
    end_date: Day | None = None,
    count: Annotated[int | None, Query(ge=1, le=9999)] = None,
    id: Guid | None = None,
):
    """The next dates of a schedule before it is saved."""
    return await read("scheduled.preview", frequency=frequency, start_date=start_date, interval=interval, days=days,
                      weekend=weekend, end_date=end_date, count=count, id=id)


@router.post("/process")
async def process(user: Editor, write: Write, body: Choices):
    """Post or skip chosen occurrences. All of them, or none."""
    args = {"items": [item.model_dump() for item in body.items]}
    return await write(user, "scheduled.process", args, request_id=body.request_id)


@router.post("/run-automatic")
async def run_automatic(user: Editor, write: Write):
    """Post what is due and set to post by itself. Calling it again does no harm."""
    return await write(user, "scheduled.run_automatic", {})


@router.get("/{id}")
async def get(user: Viewer, read: Read, id: Guid):
    return await read("scheduled.get", id=id)


@router.patch("/{id}")
async def update(user: Editor, write: Write, id: Guid, body: ScheduledChange):
    args = {"id": id, **body.model_dump(exclude_unset=True)}
    return await write(user, "scheduled.update", args, read="scheduled.get")


@router.delete("/{id}")
async def delete(user: Editor, write: Write, id: Guid, version: VersionQuery):
    args = {"id": id, "version": version}
    return await write(user, "scheduled.delete", args, read="scheduled.get", deletes=True)
