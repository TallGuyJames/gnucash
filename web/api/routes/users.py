from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import AfterValidator

from ..auth import Admin
from ..deps import Body, Db
from ..settings import clean_email

router = APIRouter(prefix="/users")

Email = Annotated[str, AfterValidator(clean_email)]
Role = Literal["viewer", "editor", "admin"]


class NewUser(Body):
    email: Email
    role: Role


class RoleChange(Body):
    role: Role


@router.get("")
async def list_users(user: Admin, db: Db):
    return {"items": db.users(), "next_cursor": None}


@router.post("", status_code=201)
async def add_user(user: Admin, db: Db, body: NewUser):
    return db.add_user(user.email, body.email, body.role)


@router.patch("/{email}")
async def change_role(user: Admin, db: Db, email: Email, body: RoleChange):
    return db.set_role(user.email, email, body.role)


@router.delete("/{email}")
async def remove_user(user: Admin, db: Db, email: Email):
    db.remove_user(user.email, email)
    return {"email": email}
