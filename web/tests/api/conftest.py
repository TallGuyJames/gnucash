import json
import time
from pathlib import Path

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from web.api.app import create_app
from web.api.settings import Settings

ORIGIN = "https://books.example.com"
ISSUER = "https://example.cloudflareaccess.com"
AUD = "a" * 64
ADMIN = "admin@example.com"
PEOPLE = {"viewer": "viewer@example.com", "editor": "editor@example.com", "admin": ADMIN}
FAKE = "web.tests.api.fake_worker:main"

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwk(key, kid):
    return {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())), "kid": kid, "alg": "RS256"}


class Cloudflare(httpx.AsyncBaseTransport):
    """Stands in for Cloudflare's key address."""

    def __init__(self):
        self.keys = [jwk(KEY, "one")]
        self.status = 200
        self.requests = []

    async def handle_async_request(self, request):
        self.requests.append(str(request.url))
        if self.status == 0:
            raise httpx.ConnectError("no network")
        return httpx.Response(self.status, json={"keys": self.keys})


def token(email=ADMIN, *, key=KEY, kid="one", alg="RS256", drop=(), **claims):
    now = int(time.time())
    payload = {"email": email, "iss": ISSUER, "aud": [AUD], "iat": now, "exp": now + 300, "sub": "s", **claims}
    for name in drop:
        del payload[name]
    return jwt.encode(payload, key, algorithm=alg, headers={"kid": kid} if kid else None)


def headers(role="admin", **extra):
    return {"Cf-Access-Jwt-Assertion": token(PEOPLE[role]), "Origin": ORIGIN, **extra}


class Book:
    """The fake worker's files."""

    def __init__(self, path: Path):
        self.path = path
        self.broken = Path(f"{path}.broken")

    def log(self) -> list[str]:
        log = Path(f"{self.path}.log")
        return log.read_text().splitlines() if log.exists() else []

    def count(self, start: str) -> int:
        return sum(line.startswith(start) for line in self.log())

    def pid(self) -> int:
        return int([line for line in self.log() if line.startswith("open ")][-1].split()[1])

    def transactions(self) -> list[dict]:
        return list(json.loads(self.path.read_text())["transactions"].values()) if self.path.exists() else []


@pytest.fixture
def book(tmp_path):
    return Book(tmp_path / "book.gnucash")


@pytest.fixture
def cloudflare():
    return Cloudflare()


@pytest.fixture
def settings(tmp_path, book):
    ui = tmp_path / "dist"
    (ui / "assets").mkdir(parents=True)
    (ui / "index.html").write_text("<title>app</title>")
    (ui / "assets" / "app-1a2b.js").write_text("run()")
    (tmp_path / "secret.txt").write_text("secret")
    return Settings(
        book=book.path,
        data=tmp_path / "data",
        cf_team="example",
        cf_aud=AUD,
        admin_email=ADMIN,
        ui=ui,
        timeout=3,
        start_timeout=20,
        worker=FAKE,
    )


@pytest.fixture
def app(settings, cloudflare):
    return create_app(settings, cloudflare)


@pytest.fixture
def client(app):
    with TestClient(app, base_url=ORIGIN) as client:
        for role in ("viewer", "editor"):
            app.state.db.add_user(ADMIN, PEOPLE[role], role)
        yield client


ACCOUNT = {"name": "Checking", "type": "BANK", "currency": "USD"}


def transaction(description="Lunch", **extra):
    splits = [{"account_id": "1" * 32, "value": "60.00"}, {"account_id": "2" * 32, "value": "-60.00"}]
    return {"date": "2026-01-31", "description": description, "currency": "USD", "splits": splits, **extra}


def wait_until(check, seconds=10):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)
