import asyncio
import base64
import hashlib
import hmac
import json
import time
from pathlib import Path

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from web.api import auth
from web.api.app import create_app
from web.api.auth import Viewer, check_roles, route_role
from web.api.errors import ApiError
from web.api.settings import Settings, SettingsError

from .conftest import ADMIN, AUD, ISSUER, KEY, ORIGIN, OTHER_KEY, PEOPLE, headers, jwk, token, transaction

ME = "/api/v1/me"


def ask(client, value):
    return client.get(ME, headers={"Cf-Access-Jwt-Assertion": value})


def refused(response, status=401, code="unauthenticated"):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def b64(data):
    return base64.urlsafe_b64encode(data if isinstance(data, bytes) else json.dumps(data).encode()).rstrip(b"=")


def claims():
    now = int(time.time())
    return {"email": ADMIN, "iss": ISSUER, "aud": [AUD], "iat": now, "exp": now + 300}


def test_good_token(client):
    response = ask(client, token())
    assert response.status_code == 200
    assert response.json() == {
        "email": ADMIN,
        "role": "admin",
        "instance_name": "GnuCash",
        "accent": None,
        "currency": "USD",
    }


def test_email_case_does_not_matter(client):
    assert ask(client, token("Admin@Example.COM")).status_code == 200


@pytest.mark.parametrize(
    "bad",
    [
        {"iss": "https://other.cloudflareaccess.com"},
        {"aud": ["b" * 64]},
        {"exp": int(time.time()) - 60},
        {"nbf": int(time.time()) + 600},
        {"key": OTHER_KEY},
        {"kid": None},
        {"alg": "RS512"},
        {"alg": "PS256"},
        {"drop": ["exp"]},
        {"drop": ["aud"]},
        {"drop": ["iss"]},
        {"drop": ["iat"]},
    ],
    ids=lambda bad: "-".join([*bad, *bad.get("drop", ())]),
)
def test_bad_token(client, bad):
    refused(ask(client, token(**bad)))


def test_alg_none(client):
    for alg in ("none", "None", "NONE"):
        unsigned = b".".join([b64({"alg": alg, "typ": "JWT", "kid": "one"}), b64(claims()), b""])
        refused(ask(client, unsigned.decode()))


def test_hs256_signed_with_the_public_key(client):
    """The classic confusion attack: the public key used as a shared secret. Signed by hand,
    because PyJWT will not make such a token."""
    public = KEY.public_key()
    for secret in (
        public.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo),
        public.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo),
        json.dumps(jwk(KEY, "one")).encode(),
    ):
        body = b".".join([b64({"alg": "HS256", "typ": "JWT", "kid": "one"}), b64(claims())])
        signature = hmac.new(secret, body, hashlib.sha256).digest()
        refused(ask(client, (body + b"." + b64(signature)).decode()))


def test_changed_claims(client):
    head, _, signature = token("viewer@example.com").split(".")
    refused(ask(client, f"{head}.{b64(claims()).decode()}.{signature}"))


@pytest.mark.parametrize("value", ["", "x", "a.b.c", "..", "é"])
def test_garbage(client, value):
    refused(ask(client, value.encode()))


def test_missing_and_repeated_header(client):
    refused(client.get(ME))
    pair = [("Cf-Access-Jwt-Assertion", token()), ("Cf-Access-Jwt-Assertion", token(PEOPLE["viewer"]))]
    refused(client.get(ME, headers=pair))


def test_unknown_email(client):
    refused(ask(client, token("stranger@example.com")), 403, "no_access")


@pytest.mark.parametrize("email", ["", None, 5, "admin@example.com ,x", "\u212adm@example.com"])
def test_unusable_email(client, email):
    refused(ask(client, token(email)), 403, "no_access")


def test_lookalike_letter_is_not_folded(client, app):
    """The Kelvin sign lower-cases to k."""
    app.state.db.add_user(ADMIN, "kim@example.com", "admin")
    refused(ask(client, token("\u212aim@example.com")), 403, "no_access")


def test_service_token_without_email(client):
    refused(ask(client, token(drop=["email"])), 403, "no_access")


def test_removed_person_is_locked_out_at_once(client):
    assert client.get(ME, headers=headers("viewer")).status_code == 200
    client.delete(f"/api/v1/users/{PEOPLE['viewer']}", headers=headers())
    refused(client.get(ME, headers=headers("viewer")), 403, "no_access")


# Signing keys


def test_keys_are_cached(client, cloudflare):
    for _ in range(5):
        assert ask(client, token()).status_code == 200
    assert cloudflare.requests == [f"{ISSUER}/cdn-cgi/access/certs"]


def test_unknown_key_id_cannot_cause_a_flood(client, cloudflare):
    assert ask(client, token()).status_code == 200
    for n in range(10):
        refused(ask(client, token(kid=f"made-up-{n}")))
    assert len(cloudflare.requests) == 1


def test_key_rotation(client, app, cloudflare):
    assert ask(client, token()).status_code == 200
    cloudflare.keys = [jwk(OTHER_KEY, "two")]
    app.state.auth.keys.tried -= 61
    assert ask(client, token(key=OTHER_KEY, kid="two")).status_code == 200
    refused(ask(client, token()))  # The old key is gone.
    assert len(cloudflare.requests) == 2


@pytest.mark.parametrize("problem", ["offline", "status", "empty", "wrong kind"])
def test_no_keys_means_nobody_gets_in(client, cloudflare, problem):
    if problem == "offline":
        cloudflare.status = 0
    elif problem == "status":
        cloudflare.status = 500
    elif problem == "empty":
        cloudflare.keys = []
    else:
        cloudflare.keys = [{"kid": "one", "kty": "oct", "k": "c2VjcmV0"}]
    for _ in range(3):
        refused(ask(client, token()), 503, "unavailable")
    assert len(cloudflare.requests) == 1


def test_old_keys_are_dropped_when_they_cannot_be_renewed(client, app, cloudflare):
    assert ask(client, token()).status_code == 200
    cloudflare.status = 0
    keys = app.state.auth.keys
    keys.fetched -= keys.MAX_AGE
    keys.tried -= keys.MAX_AGE
    refused(ask(client, token()), 503, "unavailable")
    cloudflare.status = 200
    keys.tried -= keys.RETRY_GAP
    assert ask(client, token()).status_code == 200


def test_many_requests_share_one_fetch(cloudflare):
    async def scenario():
        keys = auth.Keys("https://keys.invalid", cloudflare)
        found = await asyncio.gather(*(keys.get("one") for _ in range(20)))
        await keys.close()
        return found

    assert all(asyncio.run(scenario()))
    assert len(cloudflare.requests) == 1


# Roles


def api_routes(app):
    return [route for route in app.routes if isinstance(route, APIRoute) and route.path != "/healthz"]


def test_every_route_names_a_role(app):
    found = api_routes(app)
    assert len(found) >= 24
    for route in found:
        assert route.path.startswith("/api/v1/")
        role = route_role(route)
        assert role in auth.ROLES, route.path
        if route.methods - {"GET", "HEAD"} and route.path != "/api/v1/reports/{report}/run":
            assert role != "viewer", route.path


def test_every_route_enforces_its_role_and_sign_in(client, app):
    """Calls every route as nobody, as a stranger and as each role. A refusal must come
    before validation, so the empty bodies sent here do not matter."""
    for route in api_routes(app):
        path = route.path.replace("{id}", "0" * 32).replace("{email}", "nobody@example.com").replace("{report}", "x")
        for method in route.methods:
            refused(client.request(method, path, headers={"Origin": ORIGIN}))
            stranger = {"Cf-Access-Jwt-Assertion": token("stranger@example.com"), "Origin": ORIGIN}
            refused(client.request(method, path, headers=stranger), 403, "no_access")
            for role in auth.ROLES:
                response = client.request(method, path, headers=headers(role), json=None if method == "GET" else {})
                allowed = auth.ROLES.index(role) >= auth.ROLES.index(route_role(route))
                denied = response.status_code == 403 and response.json()["error"]["code"] == "forbidden"
                assert denied is not allowed, (role, method, path, response.text)


def test_a_route_without_a_role_stops_the_server():
    app = FastAPI()
    router = APIRouter()

    @router.get("/api/v1/open")
    async def open_route():
        return {}

    app.include_router(router)
    with pytest.raises(RuntimeError, match="does not say which role"):
        check_roles(app)


def test_a_write_open_to_viewers_stops_the_server():
    app = FastAPI()

    @app.post("/api/v1/change")
    async def change(user: Viewer):
        return {}

    with pytest.raises(RuntimeError, match="open to viewers"):
        check_roles(app)


def test_unknown_api_address_needs_sign_in(client):
    refused(client.get("/api/v1/nothing"))
    refused(client.get("/api/v1/nothing", headers=headers()), 404, "not_found")
    refused(client.post("/api/v1/nothing", headers=headers()), 404, "not_found")


# Settings and the development user


def dev(tmp_path, **extra):
    from .conftest import FAKE

    return Settings(
        book=tmp_path / "book", data=tmp_path / "data", dev_user="dev@example.com", worker=FAKE, **extra
    )


@pytest.mark.parametrize("bind", ["0.0.0.0", "::", "192.0.2.1", "example.com", ""])
def test_dev_user_refused_on_other_addresses(tmp_path, bind):
    with pytest.raises(SettingsError, match="127.0.0.1"):
        dev(tmp_path, bind=bind)


def test_dev_user_refused_with_cloudflare_settings(tmp_path):
    with pytest.raises(SettingsError, match="not both"):
        dev(tmp_path, cf_team="example", cf_aud=AUD)


def test_dev_user(tmp_path):
    with TestClient(create_app(dev(tmp_path)), base_url="http://127.0.0.1:8000") as client:
        assert {"email": "dev@example.com", "role": "admin"}.items() <= client.get(ME).json().items()
        assert client.get(ME, headers={"Host": "localhost:5173"}).status_code == 200
        refused(client.get(ME, headers={"Host": "rebound.example.com"}))
        refused(client.get(ME, headers={"Cf-Ray": "1"}))
        response = client.post(
            "/api/v1/transactions", json=transaction(), headers={"Origin": "http://127.0.0.1:8000"}
        )
        assert response.status_code == 201


def test_dev_user_refused_when_served_on_another_address(tmp_path):
    with TestClient(create_app(dev(tmp_path)), base_url="http://192.0.2.1:8000") as client:
        refused(client.get(ME, headers={"Host": "localhost"}))


ENV = {"GNCWEB_BOOK": "/b", "GNCWEB_DATA": "/d", "GNCWEB_CF_TEAM": "books", "GNCWEB_CF_AUD": AUD}


def test_settings_from_environment():
    settings = Settings.from_env({**ENV, "GNCWEB_CF_TEAM": "Books.cloudflareaccess.com", "GNCWEB_PORT": "9000", "GNCWEB_ACCENT": "#1A7f5a"})
    assert (settings.name, settings.accent) == ("GnuCash", "#1A7f5a")
    assert (settings.issuer, settings.port, settings.bind) == ("https://books.cloudflareaccess.com", 9000, "127.0.0.1")


@pytest.mark.parametrize(
    "change",
    [
        {"GNCWEB_BOOK": ""},
        {"GNCWEB_DATA": ""},
        {"GNCWEB_CF_TEAM": ""},
        {"GNCWEB_CF_AUD": ""},
        {"GNCWEB_CF_AUD": "replace-with-the-application-audience-tag"},
        {"GNCWEB_CF_TEAM": "evil.example/x"},
        {"GNCWEB_PORT": "abc"},
        {"GNCWEB_ACCENT": "red; x"},
        {"GNCWEB_TIMEOUT": "nan"},
        {"GNCWEB_IMPORT_MEMORY": "255"},
        {"GNCWEB_ADMIN_EMAIL": "not an email"},
        {"GNCWEB_ORIGIN": "books.example.com"},
        {"GNCWEB_CF_TEAM": "", "GNCWEB_CF_AUD": "", "GNCWEB_DEV_USER": "d@example.com", "GNCWEB_BIND": "0.0.0.0"},
    ],
    ids=str,
)
def test_bad_environment(change):
    with pytest.raises(SettingsError):
        Settings.from_env({**ENV, **change})


def test_error_type_defaults_to_engine():
    assert ApiError("something new", "x").status == 500


@pytest.mark.parametrize("change", ["removed", "demoted"])
def test_role_lost_while_the_body_is_still_arriving(client, app, change):
    """Otherwise an admin could hold a request open and use it to get back in."""
    db = app.state.db
    db.add_user(ADMIN, "leaver@example.com", "admin")

    async def take_away():
        if change == "removed":
            db.remove_user(ADMIN, "leaver@example.com")
        else:
            db.set_role(ADMIN, "leaver@example.com", "viewer")

    async def send():
        # TestClient joins the body first, so this talks to the app directly.
        messages = [(b'{"email": "back@example.com",', True), (b'"role": "admin"}', False)]
        sent = []

        async def receive():
            chunk, more = messages.pop(0)
            if not more:
                await take_away()
            return {"type": "http.request", "body": chunk, "more_body": more}

        async def reply(message):
            sent.append(message)

        names = {"Host": "books.example.com", "Origin": ORIGIN, "Content-Type": "application/json",
                 "Cf-Access-Jwt-Assertion": token("leaver@example.com")}
        scope = {
            "type": "http", "method": "POST", "path": "/api/v1/users", "raw_path": b"/api/v1/users", "root_path": "",
            "query_string": b"", "headers": [(k.lower().encode(), v.encode()) for k, v in names.items()],
            "server": ("127.0.0.1", 8000), "http_version": "1.1", "scheme": "http",
        }
        await app(scope, receive, reply)
        return sent[0]["status"]

    assert client.portal.call(send) == 403
    assert db.user("back@example.com") is None


def test_hostile_token_is_refused_and_cannot_forge_a_log_line(client, caplog):
    deep = base64.urlsafe_b64encode(b"[" * 20000).decode()
    forged = jwt.encode({"email": ADMIN}, KEY, "RS256", headers={"kid": "one", "crit": ["x\nERROR root: forged"]})
    for value in (f"{deep}.e30.x", forged, token(exp=float("inf"))):
        refused(ask(client, value))
    assert len(caplog.records) >= 3
    assert not any("\n" in record.getMessage() for record in caplog.records)


def test_requests_waiting_for_a_slow_failure_share_it():
    clock = [0.0]

    class Slow(httpx.AsyncBaseTransport):
        fetches = 0

        async def handle_async_request(self, request):
            self.fetches += 1
            await asyncio.sleep(0)
            clock[0] += 10
            raise httpx.ConnectTimeout("no answer")

    async def scenario():
        slow = Slow()
        keys = auth.Keys("https://keys.example.com", slow, clock=lambda: clock[0])
        found = await asyncio.gather(*(keys.get("one") for _ in range(5)), return_exceptions=True)
        assert [error.code for error in found] == ["unavailable"] * 5
        assert slow.fetches == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("kind", ["mount", "websocket", "plain"])
def test_other_kinds_of_route_stop_the_server(kind):
    app = FastAPI()

    async def endpoint(_):
        raise AssertionError

    if kind == "mount":
        app.mount("/api/v1/extra", FastAPI())
    elif kind == "websocket":
        app.add_api_websocket_route("/api/v1/extra", endpoint)
    else:
        app.add_route("/api/v1/extra", endpoint)
    with pytest.raises(RuntimeError, match="not an ordinary route"):
        check_roles(app)


@pytest.mark.parametrize("name", ["GNCWEB_CF_TEAM", "GNCWEB_CF_AUD", "GNCWEB_ADMIN_EMAIL"])
def test_each_example_value_is_refused_by_itself(name):
    lines = (Path(__file__).parents[2] / "deploy" / "gncweb.env.example").read_text().splitlines()
    [example] = [line.partition("=")[2] for line in lines if line.startswith(f"{name}=")]
    good = {**ENV, "GNCWEB_ADMIN_EMAIL": "pat@books.test"}
    Settings.from_env(good)
    for value in (example, example.upper() if name != "GNCWEB_CF_AUD" else example):
        with pytest.raises(SettingsError, match=f"{name} still holds the example"):
            Settings.from_env({**good, name: value})


def test_dev_user_refused_in_an_installed_release(tmp_path, monkeypatch):
    env = {"GNCWEB_BOOK": "/b", "GNCWEB_DATA": "/d", "GNCWEB_DEV_USER": "dev@example.com"}
    assert Settings.from_env(env).dev_user == "dev@example.com"
    (tmp_path / "RELEASE").touch()
    monkeypatch.setattr("web.api.settings.INSTALLED", tmp_path / "RELEASE")
    with pytest.raises(SettingsError, match="without signing in"):
        Settings.from_env(env)
    assert Settings.from_env({**env, "GNCWEB_REHEARSAL": "1"}).dev_user == "dev@example.com"
