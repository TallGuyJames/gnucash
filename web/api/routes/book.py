from fastapi import APIRouter

from ..auth import Viewer
from ..deps import Read

router = APIRouter()


@router.get("/book")
async def info(user: Viewer, read: Read):
    return await read("book.info")


@router.get("/currencies")
async def currencies(user: Viewer, read: Read):
    return await read("book.currencies")
