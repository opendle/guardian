"""Device lifecycle, alerts, push notifications, requests and grants end to end."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient

from pcserver.clock import FrozenClock, fmt_ts
from pcserver.db import session_scope
from pcserver.state import AppState
from pcserver.tasks import expire_requests, tick

from .conftest import Pushes, add_kid, bearer, pair_device, set_policy

SAFARI = {"kind": "app", "bundle_id": "com.apple.Safari", "app_name": "Safari"}


def events(client: TestClient, token: str, clock: FrozenClock, *evs: tuple[str, str, dict[str, Any]]) -> None:
    body = {
        "sent_at": fmt_ts(clock.now()),
        "events": [
            {"id": eid, "type": t, "at": fmt_ts(clock.now()), "session_id": "s1", "data": d}
            for eid, t, d in evs
        ],
    }
    r = client.post("/api/device/v1/events", json=body, headers=bearer(token))
    assert r.status_code == 200, r.text


def subscribe(parent: TestClient, endpoint: str = "https://push.example/1") -> None:
    r = parent.post(
        "/api/push/subscriptions", json={"endpoint": endpoint, "keys": {"p256dh": "k", "auth": "a"}}
    )
    assert r.status_code == 204


def device(parent: TestClient, device_id: str) -> dict[str, Any]:
    return parent.get(f"/api/devices/{device_id}").json()


def test_lifecycle_alerts_and_status(
    parent: TestClient, st: AppState, clock: FrozenClock, pushes: Pushes
) -> None:
    subscribe(parent)
    kid = add_kid(parent)
    did, tok = pair_device(parent, kid["id"])
    assert device(parent, did)["status"] == "online"

    # Quit → alert + push; status stopped.
    events(parent, tok, clock, ("e1", "stopping", {"reason": "quit"}))
    d = device(parent, did)
    assert d["status"] == "stopped"
    assert [a["kind"] for a in d["open_alerts"]] == ["quit"]
    assert pushes[-1]["type"] == "device_alert"
    assert pushes[-1]["url"] == f"/devices/{did}"

    # Restart closes the quit alert; unclean previous run → killed (event alert, pushed).
    clock.advance(minutes=1)
    events(
        parent,
        tok,
        clock,
        ("e2", "started", {"previous_run": {"clean_exit": False}, "boot_time": fmt_ts(clock.now())}),
    )
    parent.post("/api/device/v1/heartbeat", json={"state": {"screen": "active"}}, headers=bearer(tok))
    d = device(parent, did)
    assert d["status"] == "online" and d["open_alerts"] == []
    assert pushes[-1]["body"].startswith("The app was stopped")

    # Shutdown: no push, status off.
    n = len(pushes)
    clock.advance(minutes=1)
    events(parent, tok, clock, ("e3", "stopping", {"reason": "shutdown"}))
    assert device(parent, did)["status"] == "off"
    assert len(pushes) == n

    # Off devices never become silent.
    clock.advance(minutes=30)
    tick(st)
    assert device(parent, did)["open_alerts"] == []


def test_silent_alert_and_recovery(
    parent: TestClient, st: AppState, clock: FrozenClock, pushes: Pushes
) -> None:
    subscribe(parent)
    kid = add_kid(parent)
    did, tok = pair_device(parent, kid["id"])
    clock.advance(minutes=4)
    tick(st)
    assert device(parent, did)["status"] == "online"
    clock.advance(minutes=15)
    tick(st)
    assert device(parent, did)["open_alerts"] == []
    assert not pushes
    clock.advance(minutes=2)
    tick(st)
    tick(st)
    d = device(parent, did)
    assert d["status"] == "silent"
    assert [a["kind"] for a in d["open_alerts"]] == ["silent"]
    assert sum(1 for p in pushes if p["type"] == "device_alert") == 1
    parent.post("/api/device/v1/heartbeat", json={}, headers=bearer(tok))
    assert device(parent, did)["status"] == "online"


def test_extension_missing(parent: TestClient, clock: FrozenClock, pushes: Pushes) -> None:
    subscribe(parent)
    kid = add_kid(parent)
    did, tok = pair_device(parent, kid["id"])
    events(parent, tok, clock, ("x1", "extension_missing", {"since": fmt_ts(clock.now())}))
    assert device(parent, did)["extension"]["status"] == "missing"
    assert pushes[-1]["body"] == "Extension is missing or off."
    events(parent, tok, clock, ("x2", "extension_ok", {"version": "1.2.0"}))
    d = device(parent, did)
    assert d["extension"] == {"status": "unknown", "version": "1.2.0"}
    assert d["open_alerts"] == []


def test_unpair_event(parent: TestClient, clock: FrozenClock, pushes: Pushes) -> None:
    kid = add_kid(parent)
    did, tok = pair_device(parent, kid["id"])
    events(parent, tok, clock, ("u1", "unpair", {}))
    assert device(parent, did)["status"] == "unpaired"
    assert parent.post("/api/device/v1/heartbeat", json={}, headers=bearer(tok)).status_code == 401
    # A new code pairs the same device again.
    code = parent.post(f"/api/devices/{did}/pairing-code").json()["code"]
    r = parent.post("/api/device/v1/pair", json={"code": code, "platform": "macos"})
    assert r.json()["device_id"] == did
    assert device(parent, did)["status"] == "online"


def test_access_request_flow(
    parent: TestClient,
    st: AppState,
    clock: FrozenClock,
    pushes: Pushes,
    published: list[tuple[str, str, dict[str, Any]]],
) -> None:
    subscribe(parent)
    subscribe(parent, "https://push.example/gone")
    kid = add_kid(parent)
    did, tok = pair_device(parent, kid["id"])
    r = parent.post("/api/device/v1/check", json={"subject": SAFARI}, headers=bearer(tok)).json()
    assert (r["decision"], r["reason"]) == ("block", "Other browsers: blocked.")

    r = parent.post(
        "/api/device/v1/access-requests",
        json={"id": "r1", "check_id": r["check_id"], "subject": SAFARI, "message": "School test"},
        headers=bearer(tok),
    )
    assert r.status_code == 201
    p = [x for x in pushes if x["type"] == "access_request"]
    assert len(p) == 2  # both subscriptions tried
    assert p[0]["title"] == "Alice asks for Safari"
    assert p[0]["url"] == "/requests/r1"
    assert p[0]["actions"][0]["action"] == "approve:30"
    # The 410 subscription is removed.
    pushes.clear()
    parent.post("/api/push/test")
    assert [x["endpoint"] for x in pushes] == ["https://push.example/1"]

    reqs = parent.get("/api/requests?status=pending").json()
    assert [x["id"] for x in reqs] == ["r1"]
    assert reqs[0]["default_scope"] == {"kind": "app", "value": "com.apple.Safari", "label": "Safari"}
    assert {o["kind"] for o in reqs[0]["scope_options"]} == {"app", "group"}

    a = parent.post("/api/requests/r1/approve", json={"minutes": 20})
    assert a.status_code == 200
    assert a.json()["status"] == "approved" and a.json()["resolved_by"] == "Vincent"
    assert (f"device:{did}", "invalidate_cache", {"all": True}) in published
    resolved = [d for c, e, d in published if e == "request_resolved"]
    assert resolved[-1]["grant"]["scope"]["value"] == "com.apple.Safari"

    r = parent.post("/api/device/v1/check", json={"subject": SAFARI}, headers=bearer(tok)).json()
    assert (r["decision"], r["source"], r["ttl_seconds"]) == ("allow", "grant", 1200)
    clock.advance(minutes=19)
    r = parent.post("/api/device/v1/check", json={"subject": SAFARI}, headers=bearer(tok)).json()
    assert (r["decision"], r["ttl_seconds"]) == ("allow", 60)
    clock.advance(minutes=1)
    assert (
        parent.post("/api/device/v1/check", json={"subject": SAFARI}, headers=bearer(tok)).json()["decision"]
        == "block"
    )

    # Grants list, early end.
    g = parent.post(
        f"/api/kids/{kid['id']}/grants",
        json={"minutes": 10, "scope": {"kind": "domain", "value": "poki.com"}},
    ).json()
    assert [x["id"] for x in parent.get(f"/api/kids/{kid['id']}/grants").json()] == [g["id"]]
    assert parent.delete(f"/api/grants/{g['id']}").status_code == 204
    assert parent.get(f"/api/kids/{kid['id']}/grants").json() == []

    # Deny + expiry.
    parent.post("/api/device/v1/access-requests", json={"id": "r2", "subject": SAFARI}, headers=bearer(tok))
    assert parent.post("/api/requests/r2/deny").json()["status"] == "denied"
    assert parent.post("/api/requests/r2/approve", json={"minutes": 5}).status_code == 409
    parent.post("/api/device/v1/access-requests", json={"id": "r3", "subject": SAFARI}, headers=bearer(tok))
    clock.advance(minutes=61)
    assert expire_requests(st) == 1
    assert parent.get("/api/device/v1/access-requests/r3", headers=bearer(tok)).json()["status"] == "expired"


def test_web_request_default_scope(parent: TestClient, llm: Any) -> None:
    """Rule block: exact host (keeps www). LLM block or unknown cause: the page only."""
    set_policy(
        parent, "Games", schedule=[{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "block"}]
    )
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])
    subj = {"kind": "web", "url": "https://www.poki.com/en/g/x", "title": "Poki"}
    c = check(parent, tok, subj)
    body = {"id": "w1", "check_id": c["check_id"], "subject": subj}
    parent.post("/api/device/v1/access-requests", json=body, headers=bearer(tok))
    r = parent.get("/api/requests/w1").json()
    assert r["default_scope"] == {"kind": "domain", "value": "www.poki.com", "label": "www.poki.com"}
    # Approve without scope (push action) = the default scope of the screen.
    a = parent.post("/api/requests/w1/approve", json={"minutes": 30}).json()
    assert a["grant"]["scope"]["value"] == "www.poki.com"

    parent.patch("/api/settings", json={"default_web_action": "llm"})
    llm.answer = ("block", "Search later.", "n")
    search = {"kind": "web", "url": "https://www.google.com/search?q=x", "title": "x - Google Search"}
    c = check(parent, tok, search)
    assert c["source"] == "llm"
    body = {"id": "w3", "check_id": c["check_id"], "subject": search}
    parent.post("/api/device/v1/access-requests", json=body, headers=bearer(tok))
    r = parent.get("/api/requests/w3").json()
    assert r["default_scope"]["kind"] == "subject"
    assert [(o["kind"], o["value"]) for o in r["scope_options"]][1:] == [
        ("domain", "www.google.com"),
        ("domain", "google.com"),
    ]
    parent.post("/api/requests/w3/approve", json={"minutes": 30})
    gemini = {"kind": "web", "url": "https://gemini.google.com/app", "title": "Gemini"}
    assert check(parent, tok, gemini)["source"] != "grant"
    yt = {
        "kind": "web",
        "url": "https://www.youtube.com/watch?v=1",
        "title": "V - YouTube",
        "meta": {"site": "youtube", "video_id": "1", "channel_id": "UC1", "channel_name": "Chan"},
    }
    parent.post("/api/device/v1/access-requests", json={"id": "w2", "subject": yt}, headers=bearer(tok))
    r = parent.get("/api/requests/w2").json()
    assert r["default_scope"]["kind"] == "subject"
    assert [o["kind"] for o in r["scope_options"]] == [
        "subject",
        "youtube_channel",
        "domain",
        "domain",
        "group",
    ]
    a = parent.post(
        "/api/requests/w2/approve", json={"minutes": 5, "scope": {"kind": "youtube_channel", "value": "UC1"}}
    )
    assert a.json()["grant"]["scope"]["label"] == "Chan"
    assert (
        parent.post(
            "/api/requests/w1/approve", json={"minutes": 5, "scope": {"kind": "app", "value": "x"}}
        ).status_code
        == 400
    )


def test_challenge_continue_push_debounced(parent: TestClient, clock: FrozenClock, pushes: Pushes) -> None:
    subscribe(parent)
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])
    subj = {"kind": "web", "url": "https://www.instagram.com/", "title": "Instagram"}

    def respond(i: int, choice: str = "continue", path: str = "") -> None:
        body = {
            "id": f"c{i}",
            "subject": {**subj, "url": subj["url"] + path},
            "choice": choice,
            "at": fmt_ts(clock.now()),
        }
        assert (
            parent.post("/api/device/v1/challenge-responses", json=body, headers=bearer(tok)).status_code
            == 204
        )

    respond(1)
    clock.advance(minutes=5)
    respond(2, path="reels/")
    respond(3, "go_back")
    clock.advance(hours=23, minutes=55)
    respond(4)
    assert [p["title"] for p in pushes if p["type"] == "challenge_continue"] == [
        "Alice continued to Instagram"
    ] * 2
    parent.patch("/api/settings", json={"notify_challenge_continue": False})
    clock.advance(hours=24)
    respond(5)
    assert sum(1 for p in pushes if p["type"] == "challenge_continue") == 2


def test_clock_skew_correction(parent: TestClient, clock: FrozenClock) -> None:
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])
    client_now = clock.now() - timedelta(minutes=10)  # client clock 10 min late
    seg = {
        "id": "s1",
        "subject": {"kind": "app", "bundle_id": "com.apple.TextEdit", "app_name": "TextEdit"},
        "started_at": fmt_ts(client_now - timedelta(minutes=5)),
        "ended_at": fmt_ts(client_now),
        "open": False,
    }
    parent.post(
        "/api/device/v1/usage", json={"sent_at": fmt_ts(client_now), "segments": [seg]}, headers=bearer(tok)
    )
    tl = parent.get(f"/api/kids/{kid['id']}/timeline").json()
    act = [e for e in tl["entries"] if e["type"] == "activity"]
    assert act[0]["ended_at"] == fmt_ts(clock.now())
    assert act[0]["seconds"] == 300


def test_segment_upsert_and_bad_input(parent: TestClient, clock: FrozenClock) -> None:
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])
    subj = {"kind": "app", "bundle_id": "com.apple.TextEdit", "app_name": "TextEdit"}
    t0 = clock.now() - timedelta(minutes=2)

    def send(end: timedelta, open_: bool) -> None:
        seg = {
            "id": "s1",
            "subject": subj,
            "started_at": fmt_ts(t0),
            "ended_at": fmt_ts(t0 + end),
            "open": open_,
        }
        r = parent.post("/api/device/v1/usage", json={"segments": [seg]}, headers=bearer(tok))
        assert r.json() == {"accepted": 1}

    send(timedelta(seconds=15), True)
    send(timedelta(seconds=30), True)
    send(timedelta(seconds=20), False)  # final version wins: idle started at the last input
    send(timedelta(seconds=40), True)  # open retry after the final version: ignored
    tl = parent.get(f"/api/kids/{kid['id']}/timeline?types=activity").json()["entries"]
    assert len(tl) == 1 and tl[0]["seconds"] == 20 and tl[0]["open"] is False
    r = parent.post("/api/device/v1/check", json={"subject": {"kind": "app"}}, headers=bearer(tok))
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_request"
    r = parent.post(
        "/api/device/v1/check", json={"subject": {"kind": "web", "url": "https://x.y/"}}, headers=bearer(tok)
    )
    assert r.status_code == 200


def test_limits_across_devices(parent: TestClient, clock: FrozenClock) -> None:
    """Usage sums all devices of the kid; other kids do not count."""
    set_policy(parent, "Games", limits=[{"period": "day", "block_after_minutes": 30}])
    alice = add_kid(parent)
    bob = add_kid(parent, "Bob")
    _d1, t1 = pair_device(parent, alice["id"], "Mac 1")
    _d2, t2 = pair_device(parent, alice["id"], "Mac 2")
    _d3, t3 = pair_device(parent, bob["id"], "Bob Mac")
    game = {"kind": "web", "url": "https://poki.com/g", "title": "Poki"}
    for i, tok in enumerate((t1, t2, t3)):
        seg = {
            "id": f"g{i}",
            "subject": game,
            "started_at": fmt_ts(clock.now() - timedelta(minutes=50)),
            "ended_at": fmt_ts(clock.now() - timedelta(minutes=35)),
            "open": False,
        }
        parent.post("/api/device/v1/usage", json={"segments": [seg]}, headers=bearer(tok))
    a = parent.post("/api/device/v1/check", json={"subject": game}, headers=bearer(t1)).json()
    b = parent.post("/api/device/v1/check", json={"subject": game}, headers=bearer(t3)).json()
    assert a["decision"] == "block" and a["reason"] == "Daily limit for Games reached."
    assert b["decision"] == "allow" and b["ttl_seconds"] == 900
    with session_scope(parent.app.state.pc.sessions):  # type: ignore[attr-defined]
        pass


def test_llm_failure_and_not_configured(parent: TestClient, st: AppState, llm: Any) -> None:
    set_policy(
        parent,
        "Video streaming",
        schedule=[{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "llm"}],
    )
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])
    llm.fail = True
    subj = {
        "kind": "web",
        "url": "https://www.youtube.com/watch?v=9",
        "title": "x",
        "meta": {"site": "youtube"},
    }
    r = parent.post("/api/device/v1/check", json={"subject": subj}, headers=bearer(tok)).json()
    assert (r["decision"], r["source"], r["ttl_seconds"], r["llm_pending"]) == (
        "challenge",
        "default",
        60,
        False,
    )
    llm.fail = False
    r = parent.post("/api/device/v1/check", json={"subject": subj}, headers=bearer(tok)).json()
    assert (r["decision"], r["source"]) == ("allow", "llm")
    st.llm.client = None
    subj["url"] = "https://www.youtube.com/watch?v=10"
    r = parent.post("/api/device/v1/check", json={"subject": subj}, headers=bearer(tok)).json()
    assert (r["decision"], r["llm_pending"]) == ("challenge", False)


def test_llm_cache_until_midnight_and_instructions(parent: TestClient, clock: FrozenClock, llm: Any) -> None:
    set_policy(
        parent,
        "Video streaming",
        schedule=[{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "llm"}],
    )
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])
    subj = {
        "kind": "web",
        "url": "https://www.youtube.com/watch?v=1",
        "title": "x",
        "meta": {"site": "youtube"},
    }

    def check() -> dict[str, Any]:
        return parent.post("/api/device/v1/check", json={"subject": subj}, headers=bearer(tok)).json()

    check()
    check()
    assert len(llm.calls) == 1
    parent.patch(f"/api/kids/{kid['id']}", json={"instructions": "No YouTube on school days."})
    check()
    assert len(llm.calls) == 2
    assert llm.calls[-1]["kid"]["instructions"] == "No YouTube on school days."
    assert llm.calls[-1]["kid"]["age"] == 12
    parent.patch("/api/settings", json={"global_instructions": "Be strict."})
    check()
    assert llm.calls[-1]["global_instructions"] == "Be strict."
    # The daily review expires at local midnight.
    clock.set(clock.now().replace(hour=23, minute=58, second=0, microsecond=0))
    assert check()["ttl_seconds"] == 120
    clock.advance(minutes=2)
    check()
    assert len(llm.calls) == 4


def check(parent: TestClient, tok: str, subject: dict[str, Any]) -> dict[str, Any]:
    r = parent.post("/api/device/v1/check", json={"subject": subject}, headers=bearer(tok))
    assert r.status_code == 200, r.text
    return r.json()


def test_browsers_and_web_apps_are_blocked(parent: TestClient) -> None:
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])
    pwa = {"kind": "app", "bundle_id": "com.google.Chrome.app.abcdef", "app_name": "YouTube"}
    assert check(parent, tok, pwa)["decision"] == "block"
    safari_app = {"kind": "app", "bundle_id": "com.apple.Safari.WebApp.1234", "app_name": "Netflix"}
    assert check(parent, tok, safari_app)["decision"] == "block"
    unknown = {"kind": "app", "bundle_id": "org.example.newbrowser", "app_name": "New", "is_browser": True}
    assert check(parent, tok, unknown)["decision"] == "block"
    assert (
        check(parent, tok, {**unknown, "bundle_id": "org.example.editor", "is_browser": False})["decision"]
        == "allow"
    )
    # Chrome is checked per page, never blocked as a browser app.
    chrome = {"kind": "app", "bundle_id": "com.google.Chrome", "app_name": "Chrome", "is_browser": True}
    assert check(parent, tok, chrome)["decision"] == "allow"
    g = next(x for x in parent.get("/api/groups").json() if x["name"] == "Other browsers")
    assert {"kind": "browser", "value": "*"} in [
        {"kind": m["kind"], "value": m["value"]} for m in g["matchers"]
    ]


def seg(
    sid: str, subject: dict[str, Any], a: Any, b: Any, open_: bool = False, background: bool = False
) -> dict[str, Any]:
    return {
        "id": sid,
        "subject": subject,
        "started_at": fmt_ts(a),
        "ended_at": fmt_ts(b),
        "open": open_,
        "background": background,
    }


def test_background_media_counts_for_limits_not_screen_time(parent: TestClient, clock: FrozenClock) -> None:
    set_policy(parent, "Video streaming", limits=[{"period": "day", "block_after_minutes": 20}])
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])
    now = clock.now()
    yt = {"kind": "web", "url": "https://www.youtube.com/watch?v=1", "title": "V - YouTube"}
    pages = {"kind": "app", "bundle_id": "com.apple.iWork.Pages", "app_name": "Pages"}
    body = {
        "segments": [
            seg("p1", pages, now - timedelta(minutes=30), now - timedelta(minutes=5)),
            seg("y1", yt, now - timedelta(minutes=30), now - timedelta(minutes=5), background=True),
        ]
    }
    assert parent.post("/api/device/v1/usage", json=body, headers=bearer(tok)).json() == {"accepted": 2}
    assert check(parent, tok, yt)["decision"] == "block"
    stats = parent.get(f"/api/kids/{kid['id']}/stats").json()
    assert stats["total_seconds"] == 25 * 60
    tl = parent.get(f"/api/kids/{kid['id']}/timeline?types=activity").json()["entries"]
    assert sorted(e["background"] for e in tl) == [False, True]
    live = parent.get("/api/live/snapshot").json()["kids"][0]
    assert live["today_seconds"] == 25 * 60


def test_limit_counts_open_segment_since_last_flush(parent: TestClient, clock: FrozenClock) -> None:
    """The open segment counts up to now (max 30 s past its last flush): no overshoot by one flush."""
    set_policy(parent, "Games", limits=[{"period": "day", "block_after_minutes": 10}])
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])
    game = {"kind": "web", "url": "https://poki.com/g", "title": "Poki"}
    start = clock.now() - timedelta(minutes=10)
    body = {"segments": [seg("g1", game, start, clock.now() - timedelta(seconds=15), open_=True)]}
    parent.post("/api/device/v1/usage", json=body, headers=bearer(tok))
    assert check(parent, tok, game)["decision"] == "block"
    # A stale open segment (device gone) adds at most 30 s.
    clock.advance(minutes=5)
    stats = parent.get(f"/api/kids/{kid['id']}/stats").json()
    assert stats["total_seconds"] == 10 * 60 - 15 + 30


def test_late_sleep_event_closes_silent_alert(
    parent: TestClient, st: AppState, clock: FrozenClock, pushes: Pushes
) -> None:
    kid = add_kid(parent)
    did, tok = pair_device(parent, kid["id"])
    lid_closed = clock.now() + timedelta(seconds=30)
    clock.advance(minutes=21)
    tick(st)
    assert device(parent, did)["status"] == "silent"
    # Wake: the queued sleep event arrives with its real time.
    body = {
        "sent_at": fmt_ts(clock.now()),
        "events": [{"id": "sl1", "type": "sleep", "at": fmt_ts(lid_closed), "session_id": "s1", "data": {}}],
    }
    parent.post("/api/device/v1/events", json=body, headers=bearer(tok))
    d = device(parent, did)
    assert d["open_alerts"] == [] and d["status"] == "asleep"
    assert d["status_since"] == fmt_ts(lid_closed)
    tl = parent.get(f"/api/kids/{kid['id']}/timeline?types=device").json()["entries"]
    assert tl == []


def test_long_sleep_opens_silent_alert_without_push(
    parent: TestClient, st: AppState, clock: FrozenClock, pushes: Pushes
) -> None:
    subscribe(parent)
    kid = add_kid(parent)
    did, tok = pair_device(parent, kid["id"])
    events(parent, tok, clock, ("sl1", "sleep", {}))
    slept = fmt_ts(clock.now())
    clock.advance(hours=23)
    tick(st)
    d = device(parent, did)
    assert (d["status"], d["status_since"], d["open_alerts"]) == ("asleep", slept, [])
    clock.advance(hours=1, minutes=1)
    tick(st)
    d = device(parent, did)
    assert (d["status"], d["status_since"]) == ("silent", slept)
    assert [a["kind"] for a in d["open_alerts"]] == ["silent"]
    assert not any(p["type"] == "device_alert" for p in pushes)
    parent.post("/api/device/v1/heartbeat", json={}, headers=bearer(tok))
    assert device(parent, did)["status"] == "online"


def test_darkwake_asleep_heartbeat_never_triggers_silent_push(
    parent: TestClient, st: AppState, clock: FrozenClock, pushes: Pushes
) -> None:
    subscribe(parent)
    kid = add_kid(parent)
    did, tok = pair_device(parent, kid["id"])
    events(parent, tok, clock, ("sl1", "sleep", {}))
    slept = fmt_ts(clock.now())
    # 4 min later: macOS DarkWake sends a heartbeat with screen=asleep, then goes back to sleep.
    clock.advance(minutes=4)
    parent.post(
        "/api/device/v1/heartbeat", json={"state": {"screen": "asleep", "idle": True}}, headers=bearer(tok)
    )
    clock.advance(minutes=10)
    tick(st)
    d = device(parent, did)
    assert (d["status"], d["status_since"], d["open_alerts"]) == ("asleep", slept, [])
    assert not any(p["type"] == "device_alert" for p in pushes)
    # Real wake with active screen brings the device back online.
    parent.post(
        "/api/device/v1/heartbeat", json={"state": {"screen": "active", "idle": False}}, headers=bearer(tok)
    )
    assert device(parent, did)["status"] == "online"


def test_llm_allow_notify_and_block_ask(
    parent: TestClient, clock: FrozenClock, llm: Any, pushes: Pushes
) -> None:
    subscribe(parent)
    set_policy(
        parent,
        "Video streaming",
        schedule=[{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "llm"}],
    )
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])

    llm.answer = ("allow_notify", "Fine for now.", "Review the unsafe advice in this science video.")
    vid1 = {
        "kind": "web",
        "url": "https://www.youtube.com/watch?v=an1",
        "title": "Borderline - YouTube",
        "meta": {"site": "youtube"},
    }
    r1 = parent.post("/api/device/v1/check", json={"subject": vid1}, headers=bearer(tok)).json()
    assert (r1["decision"], r1["source"], r1["reason"]) == ("allow", "llm", None)
    assert "request_id" not in r1
    notices = [p for p in pushes if p["type"] == "llm_notice"]
    assert len(notices) == 1
    assert notices[0]["body"] == "Review the unsafe advice in this science video."
    assert notices[0]["url"] == f"/kids/{kid['id']}"
    clock.advance(hours=1)
    _, other_tok = pair_device(parent, kid["id"])
    other_video = {**vid1, "url": "https://youtu.be/an2"}
    parent.post("/api/device/v1/check", json={"subject": other_video}, headers=bearer(other_tok))
    assert sum(1 for p in pushes if p["type"] == "llm_notice") == 1
    assert llm.calls[-1]["parent_alerts_last_24h"] == {
        "total": 1,
        "this_service": 1,
        "requests_for_this_service": 0,
    }

    llm.answer = (
        "block_ask",
        "This video shows a dangerous stunt.",
        "Confirm if the lesson needs this stunt video.",
    )
    vid2 = {
        "kind": "web",
        "url": "https://www.youtube.com/watch?v=ba1",
        "title": "Maybe OK - YouTube",
        "meta": {"site": "youtube"},
    }
    r2 = parent.post("/api/device/v1/check", json={"subject": vid2}, headers=bearer(tok)).json()
    assert (r2["decision"], r2["source"], r2["reason"]) == (
        "block",
        "llm",
        "This video shows a dangerous stunt.",
    )
    assert r2["request_id"] and r2["request_expires_at"]
    req_pushes = [p for p in pushes if p["type"] == "access_request"]
    assert len(req_pushes) == 1
    assert req_pushes[0]["url"] == f"/requests/{r2['request_id']}"
    assert req_pushes[0]["body"] == "Confirm if the lesson needs this stunt video."
    # Repeat check reuses the same pending request without sending another push.
    r2_again = parent.post("/api/device/v1/check", json={"subject": vid2}, headers=bearer(tok)).json()
    assert r2_again["request_id"] == r2["request_id"]
    assert sum(1 for p in pushes if p["type"] == "access_request") == 1
    another_block = {**vid2, "url": "https://m.youtube.com/watch?v=ba2"}
    r3 = parent.post(
        "/api/device/v1/check", json={"subject": another_block}, headers=bearer(other_tok)
    ).json()
    assert r3["decision"] == "block" and "request_id" not in r3
    assert llm.calls[-1]["parent_alerts_last_24h"] == {
        "total": 2,
        "this_service": 2,
        "requests_for_this_service": 1,
    }
    assert len(parent.get("/api/requests?status=pending").json()) == 1
    # After parent denies, a repeat check stays blocked without re-creating a request.
    parent.post(f"/api/requests/{r2['request_id']}/deny")
    r2_after_deny = parent.post("/api/device/v1/check", json={"subject": vid2}, headers=bearer(tok)).json()
    assert r2_after_deny["decision"] == "block"
    assert "request_id" not in r2_after_deny
    assert sum(1 for p in pushes if p["type"] == "access_request") == 1

    kid2 = add_kid(parent, name="Bob")
    _, tok2 = pair_device(parent, kid2["id"])
    r4 = parent.post("/api/device/v1/check", json={"subject": another_block}, headers=bearer(tok2)).json()
    assert r4["request_id"]
    assert llm.calls[-1]["parent_alerts_last_24h"]["total"] == 0


def test_full_unlock_access_request(
    parent: TestClient, clock: FrozenClock, pushes: Pushes, published: list[tuple[str, str, dict[str, Any]]]
) -> None:
    subscribe(parent)
    kid = add_kid(parent)
    did, tok = pair_device(parent, kid["id"])
    body = {
        "id": "0193a6c7-0000-7000-8000-0000000000bb",
        "subject": {"kind": "app", "bundle_id": "guardian.unlock", "app_name": "Full Unlock"},
    }
    created = parent.post("/api/device/v1/access-requests", json=body, headers=bearer(tok))
    assert created.status_code == 201
    req_id = created.json()["request_id"]
    assert pushes[-1]["title"] == "Alice asks to unlock Alice MacBook"
    assert pushes[-1]["url"] == f"/requests/{req_id}"

    req = parent.get(f"/api/requests/{req_id}").json()
    assert [o["kind"] for o in req["scope_options"]] == ["unlock"]
    assert req["default_scope"]["kind"] == "unlock"

    approved = parent.post(f"/api/requests/{req_id}/approve", json={"minutes": 45})
    assert approved.status_code == 200
    assert device(parent, did)["unlocked_until"] is not None
    resolved = [
        d
        for ch, ev, d in published
        if ch == f"device:{did}" and ev == "request_resolved" and d["request_id"] == req_id
    ]
    assert len(resolved) == 1
    assert resolved[0]["status"] == "approved"
    assert resolved[0]["grant"]["scope"]["kind"] == "unlock"


def test_access_request_retry_is_one_request(parent: TestClient, pushes: Pushes) -> None:
    subscribe(parent)
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])
    body = {"id": "0193a6c7-0000-7000-8000-00000000000a", "subject": SAFARI, "message": "Test"}
    ids = {
        parent.post("/api/device/v1/access-requests", json=body, headers=bearer(tok)).json()["request_id"]
        for _ in range(3)
    }
    assert ids == {body["id"]}
    assert sum(1 for p in pushes if p["type"] == "access_request") == 1
    assert len(parent.get("/api/requests?status=pending").json()) == 1


def test_ipados_device_liveness_config_and_notifications(
    parent: TestClient, st: AppState, clock: FrozenClock, pushes: Pushes
) -> None:
    subscribe(parent)
    kid = add_kid(parent)

    # Create with platform="ipados", rename preserves platform, pair with platform="ipados".
    created = parent.post(f"/api/kids/{kid['id']}/devices", json={"name": "iPad", "platform": "ipados"})
    assert created.status_code == 201, created.text
    did = created.json()["device"]["id"]
    assert created.json()["device"]["platform"] == "ipados"
    assert created.json()["device"]["status"] == "pairing"

    renamed = parent.patch(f"/api/devices/{did}", json={"name": "Alice iPad"})
    assert renamed.status_code == 200
    assert renamed.json()["platform"] == "ipados"

    paired = parent.post(
        "/api/device/v1/pair",
        json={
            "code": created.json()["code"],
            "platform": "ipados",
            "os_version": "27.0",
            "client_version": "1.0.1",
            "hardware_model": "iPad16,6",
        },
    )
    assert paired.status_code == 200, paired.text
    tok = paired.json()["device_token"]

    # Config on iPadOS omits terminal processes; device starts online.
    cfg = parent.get("/api/device/v1/config", headers=bearer(tok))
    assert cfg.status_code == 200
    assert cfg.json()["processes"] == []
    assert device(parent, did)["status"] == "online"

    # Heartbeat keeps it online.
    clock.advance(minutes=2)
    hb_at = clock.now()
    assert parent.post("/api/device/v1/heartbeat", json={}, headers=bearer(tok)).status_code == 200
    assert device(parent, did)["status"] == "online"

    # Past silent_after_minutes (and even > 24h): asleep, never silent, zero alerts/pushes.
    clock.advance(minutes=10)
    tick(st)
    d = device(parent, did)
    assert d["status"] == "asleep"
    assert d["status_since"] == fmt_ts(hb_at)
    assert d["open_alerts"] == []
    assert pushes == []

    clock.advance(hours=30)
    tick(st)
    d = device(parent, did)
    assert d["status"] == "asleep"
    assert d["open_alerts"] == []
    assert pushes == []

    # Resuming heartbeat returns to online.
    assert parent.post("/api/device/v1/heartbeat", json={}, headers=bearer(tok)).status_code == 200
    assert device(parent, did)["status"] == "online"

    # Unlock and unpair requests use device-neutral copy (device name, never hardcoded "Mac").
    for req_id, bundle_id, verb in (
        ("0193a6c7-0000-7000-8000-0000000000c1", "guardian.unlock", "unlock"),
        ("0193a6c7-0000-7000-8000-0000000000c2", "guardian.unpair", "unpair"),
    ):
        r = parent.post(
            "/api/device/v1/access-requests",
            json={"id": req_id, "subject": {"kind": "app", "bundle_id": bundle_id, "app_name": verb}},
            headers=bearer(tok),
        )
        assert r.status_code == 201, r.text
        assert pushes[-1]["title"] == f"Alice asks to {verb} Alice iPad"
        assert "Mac" not in pushes[-1]["title"]


def test_access_request_payload_fallback_device_name() -> None:
    from pcserver.models import AccessRequest, Kid, Subject
    from pcserver.push.notify import access_request_payload

    kid = Kid(id="k1", name="Alice")
    for bundle_id, verb in (("guardian.unlock", "unlock"), ("guardian.unpair", "unpair")):
        sub = Subject(id="s1", key=f"app:{bundle_id}", kind="app", bundle_id=bundle_id)
        req = AccessRequest(id="r1", kid_id="k1", device_id="d1", subject_id="s1", subject=sub)
        payload = access_request_payload(req, kid)
        assert payload.title == f"Alice asks to {verb} this device"
