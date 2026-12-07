"""Parent-to-kid messages: send, multi-kid fan-out, ack, reply, push, reconnect, dismiss."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi.testclient import TestClient

from pcserver.clock import FrozenClock
from pcserver.state import AppState

from .conftest import LiveServer, Pushes, add_kid, bearer, login, pair_device, read_sse


def _subscribe(parent: TestClient, endpoint: str = "https://push.example/sub") -> None:
    r = parent.post(
        "/api/push/subscriptions",
        json={"endpoint": endpoint, "keys": {"p256dh": "k1", "auth": "a1"}},
    )
    assert r.status_code == 204


def test_send_single_and_multiple_kids(
    parent: TestClient,
    published: list[tuple[str, str, dict[str, Any]]],
) -> None:
    alice = add_kid(parent, "Alice")
    leo = add_kid(parent, "Leo")
    d_alice, _ = pair_device(parent, alice["id"], "Alice Mac")
    d_leo, _ = pair_device(parent, leo["id"], "Leo Mac")
    published.clear()

    r = parent.post(
        "/api/messages", json={"kid_ids": [alice["id"], leo["id"]], "body": "  Dinner in 5 min!  "}
    )
    assert r.status_code == 201, r.text
    msgs = r.json()
    assert len(msgs) == 2
    assert {m["kid_id"] for m in msgs} == {alice["id"], leo["id"]}
    assert all(m["body"] == "Dinner in 5 min!" and m["sender_name"] == "Vincent" for m in msgs)
    assert all(m["status"] == "sent" for m in msgs)

    # Devices receive SSE `message` events.
    dev_events = {(c, e, d["body"]) for c, e, d in published if e == "message" and c.startswith("device:")}
    assert dev_events == {
        (f"device:{d_alice}", "message", "Dinner in 5 min!"),
        (f"device:{d_leo}", "message", "Dinner in 5 min!"),
    }

    # Live snapshot includes active messages for each kid.
    snap = parent.get("/api/live/snapshot").json()
    by_kid = {k["kid"]["id"]: k["message"] for k in snap["kids"]}
    assert by_kid[alice["id"]]["body"] == "Dinner in 5 min!"
    assert by_kid[leo["id"]]["body"] == "Dinner in 5 min!"

    # GET /api/messages lists active messages.
    listed = parent.get("/api/messages").json()
    assert len(listed) == 2

    # Sending a new message to Alice replaces the previous one (no chat history).
    r2 = parent.post("/api/messages", json={"kid_ids": [alice["id"]], "body": "Actually 2 min!"})
    assert r2.status_code == 201
    new_alice = r2.json()[0]
    assert new_alice["id"] != msgs[0]["id"]
    listed2 = {m["kid_id"]: m for m in parent.get("/api/messages").json()}
    assert listed2[alice["id"]]["body"] == "Actually 2 min!"
    assert listed2[leo["id"]]["body"] == "Dinner in 5 min!"


def test_kid_ack_and_reply_with_push_and_multidevice_dismiss(
    parent: TestClient,
    pushes: Pushes,
    published: list[tuple[str, str, dict[str, Any]]],
    clock: FrozenClock,
) -> None:
    _subscribe(parent)
    alice = add_kid(parent, "Alice")
    leo = add_kid(parent, "Leo")
    d1, tok1 = pair_device(parent, alice["id"], "Alice MacBook")
    d2, tok2 = pair_device(parent, alice["id"], "Alice iMac")
    _, tok_leo = pair_device(parent, leo["id"], "Leo Mac")

    # Send to Alice.
    msg = parent.post("/api/messages", json={"kid_ids": [alice["id"]], "body": "Time for dinner"}).json()[0]
    published.clear()

    # Cross-kid device cannot respond.
    assert (
        parent.post(
            f"/api/device/v1/messages/{msg['id']}/respond",
            json={"action": "ack"},
            headers=bearer(tok_leo),
        ).status_code
        == 404
    )

    # Empty reply rejected.
    assert (
        parent.post(
            f"/api/device/v1/messages/{msg['id']}/respond",
            json={"action": "reply", "body": "   "},
            headers=bearer(tok1),
        ).status_code
        == 400
    )

    # Ack ("Got it") dismisses on all of Alice's devices, sends no push.
    r_ack = parent.post(
        f"/api/device/v1/messages/{msg['id']}/respond",
        json={"action": "ack"},
        headers=bearer(tok1),
    )
    assert r_ack.status_code == 200
    assert r_ack.json() == {"message_id": msg["id"], "status": "acknowledged"}
    assert pushes == []
    dismissed_devs = {c for c, e, d in published if e == "message_dismissed" and d["message_id"] == msg["id"]}
    assert dismissed_devs == {f"device:{d1}", f"device:{d2}"}

    # Send another message and let Alice reply.
    clock.advance(minutes=1)
    msg2 = parent.post(
        "/api/messages", json={"kid_ids": [alice["id"]], "body": "Did you finish math?"}
    ).json()[0]
    published.clear()
    r_rep = parent.post(
        f"/api/device/v1/messages/{msg2['id']}/respond",
        json={"action": "reply", "body": "Yes, all done!"},
        headers=bearer(tok2),
    )
    assert r_rep.status_code == 200
    assert r_rep.json() == {"message_id": msg2["id"], "status": "replied"}

    # Web Push sent once to parents.
    assert len(pushes) == 1
    p = pushes[0]
    assert p["type"] == "kid_reply"
    assert p["title"] == "Alice replied"
    assert p["body"] == "Yes, all done!"
    assert p["url"] == f"/kids/{alice['id']}"

    # Retrying the same reply is idempotent (no second push).
    r_rep2 = parent.post(
        f"/api/device/v1/messages/{msg2['id']}/respond",
        json={"action": "reply", "body": "Yes, all done!"},
        headers=bearer(tok2),
    )
    assert r_rep2.status_code == 200
    assert len(pushes) == 1

    # Parent dismisses the reply banner.
    published.clear()
    assert parent.delete(f"/api/messages/{msg2['id']}").status_code == 204
    assert parent.get("/api/messages").json() == []
    assert any(e == "message_dismissed" for _, e, _ in published)


def test_stream_delivers_pending_message_on_connect(app: Any, st: AppState, clock: FrozenClock) -> None:
    with TestClient(app) as tc:
        login(tc, st)
        kid = add_kid(tc, "Alice")
        _, token = pair_device(tc, kid["id"], "Alice Mac")
        msg = tc.post("/api/messages", json={"kid_ids": [kid["id"]], "body": "Brush your teeth"}).json()[0]

    # Connect AFTER the message was sent: device gets hello then message immediately.
    st.sse_ping_seconds = 0.2
    with LiveServer(app) as base, httpx.Client(base_url=base, timeout=10) as h:
        with h.stream("GET", "/api/device/v1/stream", headers=bearer(token)) as s:
            events = read_sse(s.iter_lines(), 2)
        assert [e for e, _ in events] == ["hello", "message"]
        assert events[1][1]["message_id"] == msg["id"]
        assert events[1][1]["body"] == "Brush your teeth"

        # After acknowledging, a fresh reconnect gets only hello (no pending message).
        assert (
            h.post(
                f"/api/device/v1/messages/{msg['id']}/respond",
                json={"action": "ack"},
                headers=bearer(token),
            ).status_code
            == 200
        )
        with h.stream("GET", "/api/device/v1/stream", headers=bearer(token)) as s:
            events2 = read_sse(s.iter_lines(), 1)
        assert [e for e, _ in events2] == ["hello"]


def test_message_expiry_and_validation(parent: TestClient, clock: FrozenClock) -> None:
    alice = add_kid(parent, "Alice")
    assert parent.post("/api/messages", json={"kid_ids": [], "body": "Hi"}).status_code == 400
    assert parent.post("/api/messages", json={"kid_ids": [alice["id"]], "body": "   "}).status_code == 400
    assert parent.post("/api/messages", json={"kid_ids": ["nope"], "body": "Hi"}).status_code == 404

    parent.post("/api/messages", json={"kid_ids": [alice["id"]], "body": "Old note"})
    assert len(parent.get("/api/messages").json()) == 1
    clock.advance(hours=25)
    assert parent.get("/api/messages").json() == []
