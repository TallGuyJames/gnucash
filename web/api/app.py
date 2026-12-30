"""Puts the API together. `create_app` is the only entry point."""

import fcntl
import importlib
import pkgutil
from contextlib import asynccontextmanager
from functools import partial

import httpx
from fastapi import APIRouter, FastAPI

from . import errors, maintenance, routes
from .auth import Auth, check_roles
from .bank_store import Imports
from .control import Control
from .db import Database
from .guard import Guard
from .reports import Reports
from .routes.book_file import sweep
from .settings import Settings, SettingsError
from .supervisor import Supervisor
from .turns import Turns
from .ui import Ui
from .writes import Writer


def create_app(settings: Settings, key_transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.data.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(settings.data / "app.lock", "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise SettingsError("Another server is already using this data folder.") from None
            sweep(settings)
            db = Database(settings.data / "app.db")
            try:
                Imports(db).expire()
                db.seed_admin(settings.admin_email or settings.dev_user)
                worker = Supervisor(settings.worker, str(settings.book), settings.timeout, settings.start_timeout)
                auth = Auth(settings, key_transport)
                writer = Writer(db, worker)
                app.state.db, app.state.worker = db, worker
                app.state.auth, app.state.writer = auth, writer
                app.state.reports = Reports(settings.book)
                app.state.exports = Turns("Several downloads are already waiting. Try again shortly.")
                control = Control(
                    settings.data,
                    {
                        "check": partial(maintenance.check, app.state),
                        "maintain": partial(maintenance.maintain, app.state),
                    },
                )
                try:
                    await worker.start()
                    await control.start()
                    yield
                finally:
                    await control.close()
                    await writer.drain()
                    await worker.close()
                    await auth.close()
            finally:
                db.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    app.state.settings = settings
    errors.install(app)

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    # Each module in routes/ has a `router`. Adding a file is enough to add a domain.
    v1 = APIRouter(prefix="/api/v1")
    for module in sorted(pkgutil.iter_modules(routes.__path__), key=lambda found: found.name):
        v1.include_router(importlib.import_module(f"{routes.__name__}.{module.name}").router)
    app.include_router(v1)
    check_roles(app)

    app.mount("/", Ui(settings.ui))
    app.add_middleware(Guard, api=app)
    return app
