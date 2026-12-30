import pytest
from fastapi.testclient import TestClient

from web.api.app import create_app
from web.api.auth import Admin
from web.api.guard import HEADERS

from .conftest import ACCOUNT, ORIGIN, headers, token, transaction, wait_until

ACCOUNTS = "/api/v1/accounts"


def test_healthz_reveals_nothing(client):
    response = client.get("/healthz")
    assert (response.status_code, response.json()) == (200, {"ok": True})


@pytest.mark.parametrize("path", ["/", "/healthz", "/api/v1/me", "/api/v1/nothing", "/missing.js"])
def test_security_headers_on_every_answer(client, path):
    for extra in ({}, headers()):
        response = client.get(path, headers=extra)
        for name, value in HEADERS.items():
            assert response.headers[name] == value
    csp = response.headers["Content-Security-Policy"]
    assert "unsafe" not in csp and "*" not in csp and "default-src 'none'" in csp


def test_crash_in_a_route_is_a_plain_error(settings, cloudflare):
    app = create_app(settings, cloudflare)

    async def broken(user: Admin):
        raise RuntimeError("private detail")

    app.router.routes.insert(0, app.router.route_class("/api/v1/broken", broken, methods=["GET"]))
    with TestClient(app, base_url=ORIGIN) as client:
        response = client.get("/api/v1/broken", headers=headers())
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal"
    assert "private" not in response.text
    assert response.headers["X-Frame-Options"] == "DENY"


# Origin


@pytest.mark.parametrize(
    "origin",
    [None, "", "null", "https://evil.example.com", f"{ORIGIN}.evil.com", f"{ORIGIN}:444", "ftp://books.example.com", "https://["],
)
def test_writes_need_the_same_origin(client, book, origin):
    sent = headers()
    del sent["Origin"]
    if origin is not None:
        sent["Origin"] = origin
    for method, path in (("POST", ACCOUNTS), ("PATCH", f"{ACCOUNTS}/{'0' * 32}"), ("DELETE", f"{ACCOUNTS}/{'0' * 32}")):
        response = client.request(method, path, headers=sent, json=ACCOUNT)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "forbidden"
    assert book.count("accounts") == 0
    assert client.get(ACCOUNTS, headers=sent).status_code == 200


def test_fixed_origin_setting(settings, cloudflare):
    from dataclasses import replace

    app = create_app(replace(settings, origin="https://public.example.com"), cloudflare)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post(ACCOUNTS, json=ACCOUNT, headers=headers()).status_code == 403
        sent = headers(Origin="https://public.example.com")
        assert client.post(ACCOUNTS, json=ACCOUNT, headers=sent).status_code == 201


# Size


def too_large(response):
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "too_large"


def test_body_size_limit(client, book, settings):
    big = b" " * (settings.max_json + 1)
    too_large(client.post(ACCOUNTS, content=big, headers=headers()))
    too_large(client.post(ACCOUNTS, content=(big[:65536] for _ in range(20)), headers=headers()))  # No length given.
    too_large(client.post(ACCOUNTS, content=b"{}", headers=headers(**{"Content-Length": "-1"})))
    assert book.count("accounts") == 0


# Validation


@pytest.mark.parametrize(
    "change, field",
    [
        ({"date": "2026-02-30"}, "date"),
        ({"date": 20260131}, "date"),
        ({"date": "2026-01-31T00:00:00"}, "date"),
        ({"currency": "usd"}, "currency"),
        ({"splits": []}, "splits"),
        ({"description": "a\x00b"}, "description"),
        ({"extra": 1}, "extra"),
        ({"request_id": "short"}, "request_id"),
        ({"splits": [{"account_id": "1" * 32, "value": 60.0}]}, "splits.0.value"),
        ({"splits": [{"account_id": "1" * 32, "value": "6e1"}]}, "splits.0.value"),
        ({"splits": [{"account_id": "1" * 32, "value": "NaN"}]}, "splits.0.value"),
        ({"splits": [{"account_id": "1" * 32, "value": "\u0661"}]}, "splits.0.value"),
        ({"splits": [{"account_id": "../etc", "value": "1"}]}, "splits.0.account_id"),
    ],
    ids=str,
)
def test_bad_fields_never_reach_the_engine(client, book, change, field):
    response = client.post("/api/v1/transactions", json={**transaction(), **change}, headers=headers())
    assert response.status_code == 422
    error = response.json()["error"]
    assert (error["code"], error["field"]) == ("invalid", field)
    assert error["message"].endswith(".") and "pattern" not in error["message"]
    assert book.count("transactions") == 0


def test_lone_surrogate_is_refused(client):
    body = b'{"name": "\\ud800", "type": "BANK", "currency": "USD"}'
    response = client.post(ACCOUNTS, content=body, headers=headers(**{"Content-Type": "application/json"}))
    assert response.status_code == 422


@pytest.mark.parametrize("body", [b"{", b"[" * 100000, b"\xff"])
def test_broken_json(client, body):
    response = client.post(ACCOUNTS, content=body, headers=headers(**{"Content-Type": "application/json"}))
    assert response.status_code in (400, 422)
    assert response.json()["error"]["code"] == "invalid"


# The UI


def test_ui_files_and_fallback(client):
    for path in ("/", "/accounts", "/accounts/123/register"):
        response = client.get(path, headers=headers())
        assert (response.status_code, response.text) == (200, "<title>app</title>")
        assert response.headers["Cache-Control"] == "no-cache"
    response = client.get("/assets/app-1a2b.js", headers=headers())
    assert response.text == "run()"
    assert "immutable" in response.headers["Cache-Control"]
    assert "javascript" in response.headers["Content-Type"]
    assert client.get("/assets/old-9z9z.js", headers=headers()).status_code == 404
    assert client.post("/", headers=headers()).status_code == 405


def test_ui_needs_a_sign_in(client):
    """The port can be reached without passing Cloudflare."""
    for path in ("/", "/accounts", "/assets/app-1a2b.js", "//api/v1/me", "/healthz/", "/missing.js"):
        response = client.get(ORIGIN + path)
        assert (response.status_code, response.json()["error"]["code"]) == (401, "unauthenticated"), path
    stranger = {"Cf-Access-Jwt-Assertion": token("stranger@example.com")}
    assert client.get("/", headers=stranger).text == "<title>app</title>"


@pytest.mark.parametrize(
    "path",
    [
        "/../secret.txt",
        "/..%2fsecret.txt",
        "/%2e%2e/secret.txt",
        "/assets/..%2f..%2fsecret.txt",
        "/assets/%2e%2e/%2e%2e/secret.txt",
        "//secret.txt",
        "/..%5csecret.txt",
        "/%00",
    ],
)
def test_no_path_traversal(app, client, path):
    """Sent as a raw path, because clients tidy up dots before sending."""
    from urllib.parse import unquote

    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": "GET",
        "path": unquote(path),
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"books.example.com"), (b"cf-access-jwt-assertion", token().encode())],
        "server": ("127.0.0.1", 8000),
        "http_version": "1.1",
        "scheme": "http",
        "app": app,
    }
    client.portal.call(app, scope, receive, send)
    body = b"".join(message.get("body", b"") for message in sent)
    assert b"secret" not in body
    assert sent[0]["status"] in (200, 404)


def test_symlink_out_of_the_ui_folder(client, settings):
    (settings.ui / "link.txt").symlink_to(settings.ui.parent / "secret.txt")
    assert client.get("/link.txt", headers=headers()).status_code == 404


def test_missing_ui_build(settings, cloudflare):
    from dataclasses import replace

    with TestClient(create_app(replace(settings, ui=settings.ui / "gone"), cloudflare), base_url=ORIGIN) as client:
        assert client.get("/", headers=headers()).status_code == 404


def test_second_server_on_the_same_data_is_refused(client, settings, cloudflare, book):
    from web.api.settings import SettingsError

    with pytest.raises(SettingsError, match="already using"):
        with TestClient(create_app(settings, cloudflare)):
            pass
    assert book.count("open") == 1


def test_clean_shutdown_closes_the_book(app, book):
    with TestClient(app, base_url=ORIGIN):
        wait_until(lambda: book.count("open") == 1)
    assert book.log()[-1] == "closed cleanly"
