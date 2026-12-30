"""The logo printed on invoices."""

from fastapi import APIRouter, Request
from fastapi.responses import Response

from ..auth import Admin, Viewer
from ..deps import Db
from ..errors import ApiError
from ..pdf import to_logo

router = APIRouter(prefix="/settings/logo")

MAX_BYTES = 2 * 1024 * 1024


@router.get("")
async def get(user: Viewer, db: Db):
    logo = db.logo()
    if logo is None:
        raise ApiError("not_found", "No logo has been added.")
    return Response(logo["png"], media_type="image/png", headers={"Cache-Control": "no-store"})


@router.put("")
async def put(user: Admin, db: Db, request: Request):
    """The body is the picture itself, sent as application/octet-stream."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/octet-stream":
        raise ApiError("invalid", "Send the file as application/octet-stream.", "file")
    data = await request.body()
    if len(data) > MAX_BYTES:
        raise ApiError("too_large", "Choose a picture smaller than 2 MB.", "file")
    return db.set_logo(user.email, await to_logo(data))


@router.delete("")
async def delete(user: Admin, db: Db):
    if db.logo() is None:
        raise ApiError("not_found", "No logo has been added.")
    db.set_logo(user.email, None)
    return {"deleted": True}
