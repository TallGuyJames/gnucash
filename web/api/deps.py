"""What routes need: the engine, the write path, and shared field types."""

from datetime import date
from typing import Annotated

from fastapi import Depends, Query, Request
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from .auth import User
from .db import Database
from .writes import Writer


class Engine:
    """Reads from the book, as the signed-in user."""

    def __init__(self, request: Request):
        self.worker = request.app.state.worker
        self.user: User = request.state.user

    async def __call__(self, op: str, timeout: float | None = None, **args):
        return await self.worker.call(op, args, self.user.email, timeout)


def _writer(request: Request) -> Writer:
    return request.app.state.writer


def _db(request: Request) -> Database:
    return request.app.state.db


Read = Annotated[Engine, Depends(Engine)]
Write = Annotated[Writer, Depends(_writer)]
Db = Annotated[Database, Depends(_db)]


class Body(BaseModel):
    """Base for request bodies. An unknown field is a mistake, so it is refused."""

    model_config = ConfigDict(extra="forbid")


def _date(value: str) -> str:
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ValueError("Enter a real date as YYYY-MM-DD.") from None
    return value


# Amounts stay strings all the way to the engine. A JSON number is refused.
Guid = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Amount = Annotated[str, Field(pattern=r"^-?[0-9]{1,15}(\.[0-9]{1,9})?$")]
Day = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"), AfterValidator(_date)]
Text = Annotated[str, Field(max_length=2000, pattern=r"^[^\x00-\x08\x0b\x0c\x0e-\x1f]*$")]
Name = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f]*$")]
# A currency code, or NAMESPACE::SYMBOL for a security.
Commodity = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f]+$")]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
Version = Annotated[str, Field(min_length=1, max_length=128)]
RequestId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")]

Limit = Annotated[int, Query(ge=1, le=500)]
Cursor = Annotated[str | None, Query(max_length=300)]
VersionQuery = Annotated[Version, Query()]
