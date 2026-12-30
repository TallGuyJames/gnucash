"""python3 -m web.api"""

import logging
import os
import sys

import uvicorn

from .app import create_app
from .settings import Settings, SettingsError


def main() -> None:
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        settings = Settings.from_env()
    except SettingsError as exc:
        sys.exit(f"Settings: {exc}")
    # Always one process: it owns the only worker that may write to the book.
    uvicorn.run(
        create_app(settings),
        host=settings.bind,
        port=settings.port,
        workers=1,
        proxy_headers=False,
        server_header=False,
        timeout_graceful_shutdown=int(settings.timeout) + 5,
    )


if __name__ == "__main__":
    main()
