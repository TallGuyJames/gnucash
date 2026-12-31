"""Receipts and other files attached to records of the book."""

import asyncio
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import FileResponse

from .. import files
from ..auth import Editor, Viewer
from ..deps import Db, Guid, Name, Read
from ..errors import ApiError

router = APIRouter(prefix="/attachments")

MOST = 100  # files on one record
CSP = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; object-src 'self'; frame-ancestors 'none'"
Kind = Annotated[Literal["transaction", "customer", "vendor", "invoice", "bill", "quote"], Query()]
Id = Annotated[int, Path(ge=1, le=2**53)]


@router.get("")
async def list_files(user: Viewer, db: Db, kind: Kind, object_id: Guid):
    return {"items": db.attachments(kind, object_id), "next_cursor": None}


@router.post("", status_code=201)
async def add(user: Editor, db: Db, read: Read, request: Request, kind: Kind, object_id: Guid,
              name: Annotated[Name, Query()]):  # fmt: skip
    """The body is the file itself. Sending the same file again changes nothing."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/octet-stream":
        raise ApiError("invalid", "Send the file as application/octet-stream.", "file")
    content = await request.body()
    if not content:
        raise ApiError("invalid", "That file is empty.", "file")
    await read(f"{kind}s.get", id=object_id)  # Refuses a record that does not exist.
    if len(db.attachments(kind, object_id)) >= MOST:
        raise ApiError("conflict", f"This already has {MOST} files.")
    sha256 = await asyncio.to_thread(files.save, request.app.state.settings.data, content)
    return db.attach(user.email, kind, object_id, name, sha256, len(content))


@router.get("/{id}/file")
async def get_file(user: Viewer, db: Db, request: Request, id: Id):
    found = db.attachment(id)
    path = files.folder(request.app.state.settings.data) / found["sha256"]
    try:
        with path.open("rb") as file:
            kind = files.shown_as(file.read(16))
    except FileNotFoundError:
        raise ApiError("not_found", "The file itself is missing on the server. Restore it from a backup.") from None
    # Sent in pieces: held whole, a few dozen slow downloads would use up the server's memory.
    return FileResponse(path, media_type=kind or "application/octet-stream", headers={
        "Content-Disposition": f"{'inline' if kind else 'attachment'}; filename*=UTF-8''{quote(found['name'], safe='')}",
        "Content-Security-Policy": CSP, "Cache-Control": "no-store"})  # fmt: skip


@router.delete("/{id}")
async def delete(user: Editor, db: Db, id: Id):
    """The daily job removes the file itself later. Backups keep it."""
    db.detach(user.email, id)
    return {"deleted": True}
