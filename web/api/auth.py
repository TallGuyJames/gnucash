"""Who is asking, and what they may do."""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Annotated

import httpx
import jwt
from fastapi import Depends, FastAPI, Request
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from starlette.datastructures import Headers

from .errors import ApiError
from .settings import Settings, clean_email, is_loopback

log = logging.getLogger("gncweb.auth")

HEADER = "cf-access-jwt-assertion"
ROLES = ("viewer", "editor", "admin")
NO_ACCESS = "You are signed in, but nobody has given you access to this book."
SIGN_IN = "Your sign-in could not be checked. Reload the page to sign in again."


@dataclass(frozen=True)
class User:
    email: str
    role: str


class Keys:
    """Cloudflare's public signing keys. Kept for an hour, then fetched again. If that
    fails there are no keys, and nobody gets in."""

    MAX_AGE = 3600
    UNKNOWN_KID_GAP = 60  # A made-up key id may cause at most one fetch per minute.
    RETRY_GAP = 5

    def __init__(self, url: str, transport: httpx.AsyncBaseTransport | None = None, clock=time.monotonic):
        self.url = url
        self.clock = clock
        self.client = httpx.AsyncClient(transport=transport, timeout=10, follow_redirects=False)
        self.keys: dict[str, jwt.PyJWK] = {}
        self.fetched = self.tried = float("-inf")
        self.lock = asyncio.Lock()

    async def close(self) -> None:
        await self.client.aclose()

    async def get(self, kid: str) -> jwt.PyJWK | None:
        """The key, or None when Cloudflare has no such key."""
        async with self.lock:
            age = self.clock() - self.fetched
            if age >= self.MAX_AGE:
                self.keys = {}
                if self.clock() - self.tried < self.RETRY_GAP:
                    raise ApiError("unavailable", "Sign-in cannot be checked right now. Try again shortly.")
                await self._fetch()
            elif kid not in self.keys and self.clock() - self.tried >= self.UNKNOWN_KID_GAP:
                await self._fetch()
            return self.keys.get(kid)

    async def _fetch(self) -> None:
        try:
            response = await self.client.get(self.url)
            response.raise_for_status()
            keys = {}
            for item in response.json()["keys"]:
                if item.get("kty") == "RSA" and item.get("kid"):
                    keys[item["kid"]] = jwt.PyJWK(item, algorithm="RS256")
            if not keys:
                raise ValueError("no usable keys")
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, jwt.PyJWTError) as exc:
            log.error("Could not fetch the sign-in keys: %s", exc)
            raise ApiError("unavailable", "Sign-in cannot be checked right now. Try again shortly.") from None
        finally:
            # Counted from the end: requests that waited for a slow failure must not each repeat it.
            self.tried = self.clock()
        self.keys = keys
        self.fetched = self.clock()


class Auth:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.keys = None if settings.dev_user else Keys(f"{settings.issuer}/cdn-cgi/access/certs", transport)

    async def close(self) -> None:
        if self.keys:
            await self.keys.close()

    async def email(self, scope) -> str:
        headers = Headers(scope=scope)
        if self.settings.dev_user:
            return self._dev_user(scope, headers)
        tokens = headers.getlist(HEADER)
        if len(tokens) != 1:
            raise ApiError("unauthenticated", SIGN_IN)
        return await self._verify(tokens[0])

    def _dev_user(self, scope, headers: Headers) -> str:
        """Settings already refuse other bind addresses. This also covers a server started
        some other way, a tunnel to this port, and a web page posing as localhost."""
        server = (scope.get("server") or ("",))[0]
        host = headers.get("host", "").rsplit(":", 1)[0]
        if not is_loopback(server) or not is_loopback(host) or any(k.startswith("cf-") for k in headers.keys()):
            raise ApiError("unauthenticated", "The development user only works on this machine.")
        return self.settings.dev_user

    async def _verify(self, token: str) -> str:
        try:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if header.get("alg") != "RS256" or not isinstance(kid, str):
                raise jwt.InvalidTokenError("wrong algorithm or no key id")
            key = await self.keys.get(kid)
            if key is None:
                raise jwt.InvalidTokenError("unknown key id")
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.settings.cf_aud,
                issuer=self.settings.issuer,
                leeway=10,
                options={"require": ["exp", "iat", "iss", "aud"]},
            )
        except (jwt.PyJWTError, ValueError, OverflowError, RecursionError) as exc:
            log.warning("Refused a sign-in token: %.200r", exc)  # Quoted: the sender chose some of it.
            raise ApiError("unauthenticated", SIGN_IN) from None
        try:
            return clean_email(claims.get("email") or "")
        except (ValueError, AttributeError):
            raise ApiError("no_access", "This sign-in has no usable email address.") from None


# Roles. Every route takes one of these; create_app refuses to start otherwise.


class Require:
    def __init__(self, role: str):
        self.role = role

    async def __call__(self, request: Request) -> User:
        """Looks the person up again: this runs after the body has arrived, and someone who
        sends one slowly may have lost their role since the request began."""
        found = request.app.state.db.user(request.state.user.email)
        if not found:
            raise ApiError("no_access", NO_ACCESS)
        user = User(found["email"], found["role"])
        if ROLES.index(user.role) < ROLES.index(self.role):
            raise ApiError("forbidden", f"You need the {self.role} role to do this.")
        return user


Viewer = Annotated[User, Depends(Require("viewer"))]
Editor = Annotated[User, Depends(Require("editor"))]
Admin = Annotated[User, Depends(Require("admin"))]

PUBLIC = {"/healthz"}
# Sent as POST only for the size of the request. They change nothing.
READ_ONLY_POSTS = {"/api/v1/reports/{report}/run"}


def route_role(route: APIRoute) -> str | None:
    """The highest role a route asks for, or None."""

    def walk(dependant: Dependant):
        if isinstance(dependant.call, Require):
            yield dependant.call.role
        for child in dependant.dependencies:
            yield from walk(child)

    return max(walk(route.dependant), key=ROLES.index, default=None)


def check_roles(app: FastAPI) -> None:
    for route in app.routes:
        if not isinstance(route, APIRoute):
            # A mounted app, a WebSocket or a plain route has no role that could be checked.
            if route.path.startswith("/api"):
                raise RuntimeError(f"{route.path} is not an ordinary route, so its role cannot be checked")
            continue
        if route.path in PUBLIC:
            continue
        role = route_role(route)
        if role is None:
            raise RuntimeError(f"{route.path} does not say which role it needs")
        if role == "viewer" and not route.methods <= {"GET", "HEAD"} and route.path not in READ_ONLY_POSTS:
            raise RuntimeError(f"{route.path} changes data but is open to viewers")
