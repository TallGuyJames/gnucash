"""The outermost layer: security headers, sign-in, origin and size checks.

Plain ASGI, so it runs before FastAPI reads or parses anything.
"""

import logging
from urllib.parse import urlsplit

from fastapi import HTTPException
from starlette.datastructures import Headers, MutableHeaders

from .auth import NO_ACCESS, User
from .errors import ApiError, error_response

log = logging.getLogger("gncweb")

CSP = "; ".join(
    (
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data: blob:",
        "font-src 'self'",
        "connect-src 'self'",
        "manifest-src 'self'",
        "frame-src 'self' blob:",
        "form-action 'self'",
        "base-uri 'none'",
        "object-src 'none'",
        "frame-ancestors 'none'",
    )
)

# Referrer-Policy must not be no-referrer: browsers then send "Origin: null" on writes.
HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=(), payment=(), usb=()",
    "Strict-Transport-Security": "max-age=31536000",
}

SAFE = {"GET", "HEAD"}
ON_TRIAL = "The program is being updated. You can look, but not change anything yet. Try again in a few minutes."


class Guard:
    def __init__(self, app, api):
        self.app = app
        self.state = api.state

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = False
        is_api = scope["path"] == "/api" or scope["path"].startswith("/api/")

        async def send_with_headers(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                for name, value in HEADERS.items():
                    headers.setdefault(name, value)  # A route may set its own, stricter or not.
                if is_api:
                    headers.setdefault("Cache-Control", "no-store")
            await send(message)

        try:
            if is_api:
                receive = await self._check(scope, receive)
            elif scope["path"] != "/healthz":
                # Any signed-in person may load the app, which then tells them they have no access.
                await self.state.auth.email(scope)
            await self.app(scope, receive, send_with_headers)
        except Exception as exc:
            if started:
                raise
            if not isinstance(exc, ApiError):
                log.exception("Unhandled error on %s %r", scope["method"], scope["path"])
                exc = ApiError("internal", "Something went wrong on the server.")
            await error_response(exc)(scope, receive, send_with_headers)

    async def _check(self, scope, receive):
        headers = Headers(scope=scope)
        email = await self.state.auth.email(scope)
        user = self.state.db.user(email)
        if not user:
            raise ApiError("no_access", NO_ACCESS)
        if scope["method"] not in SAFE:
            self._check_origin(headers)
            # If the new release fails, the book from before it comes back. A change made now would be lost.
            if self.state.settings.trial.exists():
                raise ApiError("unavailable", ON_TRIAL)
        scope.setdefault("state", {})["user"] = User(email, user["role"])
        return self._limit(headers, receive)

    def _check_origin(self, headers: Headers) -> None:
        origin = headers.get("origin", "").lower()
        if self.state.settings.origin:
            same = origin == self.state.settings.origin
        else:
            # A browser cannot be made to lie about Host. The scheme is not compared, because
            # TLS ends in front of this server.
            try:
                parts = urlsplit(origin)
                same = parts.scheme in ("http", "https") and parts.netloc == headers.get("host", "").lower() != ""
            except ValueError:
                same = False
        if not same:
            raise ApiError("forbidden", "This request did not come from the app.")

    def _limit(self, headers: Headers, receive):
        settings = self.state.settings
        kind = headers.get("content-type", "application/json").split(";")[0].strip().lower()
        upload = kind in ("multipart/form-data", "application/octet-stream")
        limit = settings.max_upload if upload else settings.max_json
        length = headers.get("content-length", "0")
        if not length.isdecimal() or int(length) > limit:
            raise ApiError("too_large", "The request is too large.")
        seen = 0

        async def limited():
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > limit:
                # FastAPI turns any other exception raised here into a 400.
                raise HTTPException(413)
            return message

        return limited
