import asyncio

from fastapi import APIRouter, Request

from ..auth import Viewer
from ..deps import Read
from ..errors import ApiError

router = APIRouter()


@router.get("/me")
async def me(user: Viewer, request: Request, read: Read):
    """Who is signed in and which book this is. Still answers when the engine is down or busy."""
    settings = request.app.state.settings
    try:
        currency = (await asyncio.wait_for(read("book.info"), 3))["currency"]
    except (ApiError, TimeoutError):
        currency = None
    return {
        "email": user.email,
        "role": user.role,
        "instance_name": settings.name,
        "accent": settings.accent or None,
        "currency": currency,
    }
