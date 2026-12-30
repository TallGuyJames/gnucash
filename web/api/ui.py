"""Serves the built UI. Paths the UI routes itself get index.html."""

from pathlib import PurePosixPath

from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles


class Ui(StaticFiles):
    def __init__(self, directory):
        super().__init__(directory=directory, check_dir=False)

    async def check_config(self) -> None:
        """A missing build gives 404, not a crash."""

    async def get_response(self, path: str, scope):
        if scope["path"].startswith("/api/") or scope["path"] == "/api" or "\0" in path:
            raise HTTPException(404)
        try:
            response = await super().get_response("index.html" if path == "." else path, scope)
        except HTTPException as exc:
            # A missing file with an extension is a missing file, not a page of the app.
            if exc.status_code != 404 or PurePosixPath(path).suffix:
                raise
            path = "index.html"
            response = await super().get_response(path, scope)
        hashed = path.startswith("assets/")  # Vite puts a content hash in these names.
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if hashed else "no-cache"
        return response
