from fastapi import APIRouter

from ..auth import Viewer

router = APIRouter()


@router.get("/me")
async def me(user: Viewer):
    return {"email": user.email, "role": user.role}
