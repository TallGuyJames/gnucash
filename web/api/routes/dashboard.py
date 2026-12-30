from fastapi import APIRouter

from ..auth import Viewer
from ..deps import Read

router = APIRouter()


@router.get("/dashboard")
async def dashboard(user: Viewer, read: Read):
    return await read("dashboard.get")
