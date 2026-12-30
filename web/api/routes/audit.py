from typing import Annotated

from fastapi import APIRouter, Query

from ..auth import Admin
from ..deps import Day, Db, Limit

router = APIRouter()

Filter = Annotated[str | None, Query(max_length=254)]


@router.get("/audit")
async def audit_log(
    user: Admin,
    db: Db,
    email: Filter = None,
    op: Filter = None,
    object_id: Filter = None,
    date_from: Day | None = None,
    date_to: Day | None = None,
    limit: Limit = 50,
    cursor: Annotated[int | None, Query(ge=0, lt=2**63)] = None,
):
    """Days are UTC, like the times in the log."""
    return db.audit(
        email=email.strip().lower() if email else None,
        op=op or None,
        object_id=object_id or None,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        cursor=cursor,
    )
