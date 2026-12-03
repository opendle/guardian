"""Passkey registration and login with a software authenticator."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from webauthn.helpers.encode_cbor import encode_cbor

from pcserver.auth.sessions import COOKIE, create_invite
from pcserver.clock import FrozenClock
from pcserver.db import session_scope
from pcserver.state import AppState

ORIGIN = "http://localhost:5173"
RP_ID = "localhost"


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class SoftAuthenticator:
    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(16)
        self.count = 0
        self.user_handle: str | None = None

    def _client_data(self, typ: str, challenge: str, origin: str) -> bytes:
        return json.dumps(
            {"type": typ, "challenge": challenge, "origin": origin, "crossOrigin": False}
        ).encode()

    def create(self, options: dict[str, Any], origin: str = ORIGIN) -> dict[str, Any]:
        assert options["rp"]["id"] == RP_ID
        assert options["authenticatorSelection"]["residentKey"] == "required"
        self.user_handle = options["user"]["id"]
        nums = self.key.public_key().public_numbers()
        cose = encode_cbor(
            {1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")}
        )
        auth_data = (
            hashlib.sha256(RP_ID.encode()).digest()
            + bytes([0x45])  # UP | UV | AT
            + struct.pack(">I", self.count)
            + bytes(16)
            + struct.pack(">H", len(self.cred_id))
            + self.cred_id
            + cose
        )
        att = encode_cbor({"fmt": "none", "attStmt": {}, "authData": auth_data})
        cd = self._client_data("webauthn.create", options["challenge"], origin)
        return {
            "id": b64(self.cred_id),
            "rawId": b64(self.cred_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": b64(cd),
                "attestationObject": b64(att),
                "transports": ["internal", "hybrid"],
            },
            "clientExtensionResults": {},
        }

    def get(self, options: dict[str, Any], origin: str = ORIGIN) -> dict[str, Any]:
        self.count += 1
        auth_data = hashlib.sha256(RP_ID.encode()).digest() + bytes([0x05]) + struct.pack(">I", self.count)
        cd = self._client_data("webauthn.get", options["challenge"], origin)
        sig = self.key.sign(auth_data + hashlib.sha256(cd).digest(), ec.ECDSA(hashes.SHA256()))
        return {
            "id": b64(self.cred_id),
            "rawId": b64(self.cred_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": b64(cd),
                "authenticatorData": b64(auth_data),
                "signature": b64(sig),
                "userHandle": self.user_handle,
            },
            "clientExtensionResults": {},
        }


def invite(st: AppState, name: str = "Vincent") -> str:
    with session_scope(st.sessions) as db:
        _inv, token = create_invite(db, name, st.clock.now())
    return token


def register(client: TestClient, token: str, auth: SoftAuthenticator) -> Any:
    o = client.post("/api/auth/register/options", json={"token": token}).json()
    return client.post(
        "/api/auth/register/verify",
        json={"flow_id": o["flow_id"], "credential": auth.create(o["options"])},
        headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) Safari/604.1"},
    )


def test_register_login_logout(client: TestClient, st: AppState) -> None:
    token = invite(st)
    assert client.get(f"/api/auth/invites/{token}").json()["name"] == "Vincent"
    auth = SoftAuthenticator()
    r = register(client, token, auth)
    assert r.status_code == 200, r.text
    assert r.json()["adult"]["name"] == "Vincent"
    assert r.json()["passkeys"][0]["label"] == "iPhone Safari"
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Secure" not in cookie
    assert client.get("/api/auth/me").status_code == 200
    # Invite is single use.
    assert client.get(f"/api/auth/invites/{token}").status_code == 404
    assert client.post("/api/auth/register/options", json={"token": token}).status_code == 404

    assert client.post("/api/auth/logout").status_code == 204
    client.cookies.clear()
    assert client.get("/api/auth/me").status_code == 401

    o = client.post("/api/auth/login/options").json()
    assert o["options"]["rpId"] == RP_ID
    r = client.post(
        "/api/auth/login/verify", json={"flow_id": o["flow_id"], "credential": auth.get(o["options"])}
    )
    assert r.status_code == 200, r.text
    assert client.get("/api/auth/me").json()["passkeys"][0]["last_used_at"] is not None
    assert COOKIE in client.cookies


def test_login_rejects_wrong_origin_and_replay(client: TestClient, st: AppState) -> None:
    auth = SoftAuthenticator()
    assert register(client, invite(st), auth).status_code == 200
    client.cookies.clear()
    o = client.post("/api/auth/login/options").json()
    r = client.post(
        "/api/auth/login/verify",
        json={"flow_id": o["flow_id"], "credential": auth.get(o["options"], "https://evil.example")},
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "passkey_invalid"
    # The flow is single use.
    r = client.post(
        "/api/auth/login/verify", json={"flow_id": o["flow_id"], "credential": auth.get(o["options"])}
    )
    assert r.json()["error"]["code"] == "flow_expired"
    o = client.post("/api/auth/login/options").json()
    r = client.post(
        "/api/auth/login/verify",
        json={"flow_id": o["flow_id"], "credential": SoftAuthenticator().get(o["options"])},
    )
    assert r.json()["error"]["code"] == "passkey_unknown"


def test_expired_invite(client: TestClient, st: AppState, clock: FrozenClock) -> None:
    token = invite(st)
    clock.advance(hours=25)
    assert client.get(f"/api/auth/invites/{token}").status_code == 404


def test_session_expiry_slides(client: TestClient, st: AppState, clock: FrozenClock) -> None:
    assert register(client, invite(st), SoftAuthenticator()).status_code == 200
    for _ in range(4):
        clock.advance(days=60)
        assert client.get("/api/auth/me").status_code == 200
    clock.advance(days=91)
    assert client.get("/api/auth/me").status_code == 401


def test_second_passkey_and_adults(client: TestClient, st: AppState) -> None:
    a1 = SoftAuthenticator()
    me = register(client, invite(st), a1).json()
    o = client.post("/api/auth/passkeys/options").json()
    assert [c["id"] for c in o["options"]["excludeCredentials"]] == [b64(a1.cred_id)]
    a2 = SoftAuthenticator()
    r = client.post(
        "/api/auth/passkeys/verify", json={"flow_id": o["flow_id"], "credential": a2.create(o["options"])}
    )
    keys = r.json()["passkeys"]
    assert len(keys) == 2
    assert client.delete(f"/api/auth/passkeys/{keys[0]['id']}").status_code == 204
    assert client.delete(f"/api/auth/passkeys/{keys[1]['id']}").status_code == 409

    inv = client.post("/api/adults/invites", json={"name": "Partner"}).json()
    assert inv["url"].startswith("http://localhost:5173/invite/")
    other = TestClient(client.app)
    r = register(other, inv["url"].rsplit("/", 1)[1], SoftAuthenticator())
    assert r.status_code == 200
    adults = client.get("/api/adults").json()
    assert [a["name"] for a in adults] == ["Vincent", "Partner"]
    assert client.delete(f"/api/adults/{me['adult']['id']}").status_code == 409
    assert client.delete(f"/api/adults/{r.json()['adult']['id']}").status_code == 204
    assert other.get("/api/auth/me").status_code == 401
