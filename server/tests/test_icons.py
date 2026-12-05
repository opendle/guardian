from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from pcserver.api import icons
from pcserver.auth.sessions import create_invite
from pcserver.db import session_scope
from pcserver.state import AppState

from .conftest import add_kid, bearer, pair_device

TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def test_web_icon_html_link_and_parent_domain_fallback(
    parent: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    pages: dict[str, tuple[bytes, str]] = {
        "https://ide.crunchlabs.com/": (b"<html><head><title>IDE</title></head></html>", "text/html"),
        "https://crunchlabs.com/": (
            b'<html><head><link rel="icon" href="/assets/brand.png"></head></html>',
            "text/html",
        ),
        "https://crunchlabs.com/assets/brand.png": (TINY_PNG, "image/png"),
    }

    async def fake_fetch(url: str, _max_bytes: int) -> tuple[bytes, str] | None:
        calls.append(url)
        return pages.get(url)

    monkeypatch.setattr(icons, "fetch_url", fake_fetch)

    r1 = parent.get("/api/icons/web", params={"host": "ide.crunchlabs.com"})
    assert r1.status_code == 200
    assert r1.headers["content-type"] == "image/png"
    assert r1.content == TINY_PNG
    n = len(calls)
    assert n >= 3

    # Second call hits disk cache with zero outbound fetches.
    r2 = parent.get("/api/icons/web", params={"host": "ide.crunchlabs.com"})
    assert r2.status_code == 200
    assert len(calls) == n


def test_web_icon_rejects_bad_hosts_and_negative_caches(
    parent: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert parent.get("/api/icons/web", params={"host": "localhost"}).status_code == 400
    assert parent.get("/api/icons/web", params={"host": "../etc/passwd"}).status_code == 400

    calls: list[str] = []

    async def fake_fetch(url: str, _max_bytes: int) -> tuple[bytes, str] | None:
        calls.append(url)
        return None

    monkeypatch.setattr(icons, "fetch_url", fake_fetch)
    assert parent.get("/api/icons/web", params={"host": "missing.example"}).status_code == 404
    n = len(calls)
    assert parent.get("/api/icons/web", params={"host": "missing.example"}).status_code == 404
    assert len(calls) == n


def test_app_icon_upload_and_fetch(parent: TestClient) -> None:
    kid = add_kid(parent)
    _, tok = pair_device(parent, kid["id"])

    assert parent.get("/api/icons/app/com.t3tools.t3code").status_code == 404

    # Non-PNG body rejected.
    bad = parent.put(
        "/api/device/v1/icons/com.t3tools.t3code",
        headers={**bearer(tok), "content-type": "image/png"},
        content=b"not a png",
    )
    assert bad.status_code == 400

    ok = parent.put(
        "/api/device/v1/icons/com.t3tools.t3code",
        headers={**bearer(tok), "content-type": "image/png"},
        content=TINY_PNG,
    )
    assert ok.status_code == 204

    got = parent.get("/api/icons/app/com.t3tools.t3code")
    assert got.status_code == 200
    assert got.headers["content-type"] == "image/png"
    assert got.content == TINY_PNG


def test_http_link_login_and_second_device_link(client: TestClient, st: AppState) -> None:
    # Default test fixture uses http://localhost:5173 (plain HTTP mode).
    assert client.get("/api/auth/mode").json() == {"http_mode": True}

    with session_scope(st.sessions) as db:
        _, token = create_invite(db, "Alice Parent", st.clock.now())

    info = client.get(f"/api/auth/invites/{token}").json()
    assert info["allow_link_login"] is True
    assert info["is_login"] is False

    r = client.post("/api/auth/invites/accept", json={"token": token})
    assert r.status_code == 200
    assert r.json()["adult"]["name"] == "Alice Parent"

    # Reusing the link fails.
    assert client.post("/api/auth/invites/accept", json={"token": token}).status_code == 400

    # Signed-in parent can create a 15-minute sign-in link for another device.
    link = client.post("/api/auth/login-link")
    assert link.status_code == 201
    tok2 = link.json()["url"].rsplit("/", 1)[-1]
    assert client.get(f"/api/auth/invites/{tok2}").json()["is_login"] is True

    # HTTPS deployments forbid plain-HTTP invite acceptance.
    st.config.public_url = "https://guardian.example.org"
    assert client.get("/api/auth/mode").json() == {"http_mode": False}
    assert client.post("/api/auth/invites/accept", json={"token": tok2}).status_code == 403
