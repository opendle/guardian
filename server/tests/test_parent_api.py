"""Parent API: CRUD, timeline, stats, unknown, live, static files, CLI, demo data."""

from __future__ import annotations

import json
import plistlib
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from pcserver.cli import main as admin
from pcserver.clock import FrozenClock, fmt_ts
from pcserver.config import Config
from pcserver.db import session_scope
from pcserver.demo import demo_seed
from pcserver.models import IgnoredItem, Matcher
from pcserver.state import AppState

from .conftest import LiveServer, add_kid, bearer, group_id, login, pair_device, read_sse, set_policy


def test_requires_session(client: TestClient) -> None:
    for path in (
        "/api/kids",
        "/api/groups",
        "/api/settings",
        "/api/requests",
        "/api/live/snapshot",
        "/api/auth/me",
    ):
        r = client.get(path)
        assert r.status_code == 401, path
        assert r.json()["error"]["code"] == "unauthorized"


def test_kids_crud(parent: TestClient) -> None:
    kid = add_kid(parent)
    assert kid["age"] == 12
    r = parent.patch(f"/api/kids/{kid['id']}", json={"name": "Alicia", "birthdate": None})
    assert r.json()["name"] == "Alicia" and r.json()["age"] is None
    assert [k["name"] for k in parent.get("/api/kids").json()] == ["Alicia"]
    assert parent.post("/api/kids", json={"name": ""}).status_code == 400
    _did, tok = pair_device(parent, kid["id"])
    assert parent.delete(f"/api/kids/{kid['id']}").status_code == 204
    assert parent.get(f"/api/kids/{kid['id']}").status_code == 404
    assert parent.post("/api/device/v1/heartbeat", json={}, headers=bearer(tok)).status_code == 401


def test_devices(parent: TestClient, clock: FrozenClock) -> None:
    kid = add_kid(parent)
    r = parent.post(f"/api/kids/{kid['id']}/devices", json={"name": "Mac"}).json()
    assert r["device"]["status"] == "pairing"
    assert len(r["code"]) == 9 and r["code"][4] == "-"
    assert r["device"]["pairing_expires_at"] == fmt_ts(clock.now() + timedelta(minutes=15))
    clock.advance(minutes=16)
    assert parent.post("/api/device/v1/pair", json={"code": r["code"]}).status_code == 404
    assert parent.get(f"/api/devices/{r['device']['id']}").json()["pairing_expires_at"] is None
    assert parent.patch(f"/api/devices/{r['device']['id']}", json={"name": "iMac"}).json()["name"] == "iMac"
    # Never paired: delete removes it.
    assert parent.delete(f"/api/devices/{r['device']['id']}").status_code == 204
    assert parent.get("/api/devices").json() == []
    did, _tok = pair_device(parent, kid["id"])
    assert parent.delete(f"/api/devices/{did}").status_code == 204
    assert parent.get("/api/devices").json() == []
    assert parent.get("/api/devices?include_revoked=true").json()[0]["status"] == "revoked"
    assert parent.delete(f"/api/devices/{did}").status_code == 409


def test_pair_rate_limit(client: TestClient) -> None:
    from pcserver.device.routes import pair_limiter

    pair_limiter.hits.clear()
    for _ in range(10):
        assert client.post("/api/device/v1/pair", json={"code": "AAAA-AAAA"}).status_code == 404
    r = client.post("/api/device/v1/pair", json={"code": "AAAA-AAAA"})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    pair_limiter.hits.clear()


YT_PAGE = """<html><head><meta property="og:title" content="I Built a Glitter Bomb &amp; More">
<meta name="description" content="Engineering for good."></head><body><script>
var ytInitialPlayerResponse = {"videoDetails":{"videoId":"abc123","channelId":"UCY1kMZp36IQSyNx_9h4mpCg",
"lengthSeconds":"1234","author":"Mark Rober","isLiveContent":false},
"microformat":{"ownerChannelName":"Mark Rober"}};
var x = {"ownerProfileUrl":"http://www.youtube.com/@MarkRober"};</script></body></html>"""


def test_preview_fetches_page_details(parent: TestClient, llm: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from pcserver import enrich

    fetched: list[str] = []

    async def fake(url: str) -> str:
        fetched.append(url)
        return YT_PAGE

    monkeypatch.setattr(enrich, "fetch_text", fake)
    kid = add_kid(parent)
    group = next(g for g in parent.get("/api/groups").json() if g["name"] == "Video streaming")
    body = {"enabled": True, "all_kids": True, "kid_ids": [], "limits": []}
    body["schedule"] = [{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "llm"}]
    if group["policies"]:
        parent.put(f"/api/policies/{group['policies'][0]['id']}", json=body)
    else:
        parent.post(f"/api/groups/{group['id']}/policies", json=body)
    url = "https://www.youtube.com/watch?v=abc123"
    r = parent.post(f"/api/kids/{kid['id']}/preview", json={"subject": {"kind": "web", "url": url}})
    assert r.status_code == 200, r.text
    pv = r.json()
    assert fetched == [url]
    assert pv["title"] == "I Built a Glitter Bomb & More" and pv["channel"] == "Mark Rober"
    assert pv["source"] == "llm" and pv["parent_note"] == "Educational."
    sent = json.dumps(llm.calls[-1])
    assert "Mark Rober" in sent and "Glitter Bomb" in sent
    # A subject with meta (from a device) is not fetched again.
    subj = {"kind": "web", "url": url, "title": "x", "meta": {"site": "youtube", "video_id": "abc123"}}
    parent.post(f"/api/kids/{kid['id']}/preview", json={"subject": subj})
    assert fetched == [url]


def test_unlock_codes(parent: TestClient, clock: FrozenClock) -> None:
    from pcserver.device.routes import unlock_limiter

    unlock_limiter.hits.clear()
    alice, bob = add_kid(parent), add_kid(parent, "Bob")
    did, tok = pair_device(parent, alice["id"])
    _bid, bob_tok = pair_device(parent, bob["id"], "Bob Mac")
    assert parent.post(f"/api/kids/{alice['id']}/unlock-codes", json={"minutes": 1}).status_code == 400
    r = parent.post(f"/api/kids/{alice['id']}/unlock-codes", json={"minutes": 30})
    assert r.status_code == 201, r.text
    code = r.json()["code"]
    assert len(code) == 6 and code.isdigit() and r.json()["minutes"] == 30
    assert r.json()["expires_at"] == fmt_ts(clock.now() + timedelta(minutes=10))
    # Another kid's device cannot use it.
    assert (
        parent.post("/api/device/v1/unlock", json={"code": code}, headers=bearer(bob_tok)).status_code == 404
    )
    r = parent.post("/api/device/v1/unlock", json={"code": f"{code[:3]} {code[3:]}"}, headers=bearer(tok))
    assert r.status_code == 200, r.text
    until = clock.now() + timedelta(minutes=30)
    assert r.json() == {"until": fmt_ts(until), "minutes": 30}
    assert parent.get(f"/api/devices/{did}").json()["unlocked_until"] == fmt_ts(until)
    # Lock early from the device menu.
    clock.advance(minutes=5)
    ev = {
        "id": "6f0c1d1e-0000-4000-8000-000000000001",
        "type": "relocked",
        "at": fmt_ts(clock.now()),
        "data": {},
    }
    r = parent.post("/api/device/v1/events", json={"events": [ev]}, headers=bearer(tok))
    assert r.status_code == 200, r.text
    assert parent.get(f"/api/devices/{did}").json()["unlocked_until"] is None
    # Expired code.
    code = parent.post(f"/api/kids/{alice['id']}/unlock-codes", json={"minutes": 15}).json()["code"]
    clock.advance(minutes=11)
    assert parent.post("/api/device/v1/unlock", json={"code": code}, headers=bearer(tok)).status_code == 404
    # Rate limit per device: 5 failures in 10 min (one above).
    for _ in range(4):
        parent.post("/api/device/v1/unlock", json={"code": "000000"}, headers=bearer(tok))
    r = parent.post("/api/device/v1/unlock", json={"code": "000000"}, headers=bearer(tok))
    assert r.status_code == 429
    unlock_limiter.hits.clear()


def test_seed_groups(parent: TestClient) -> None:
    groups = {g["name"]: g for g in parent.get("/api/groups").json()}
    assert set(groups) >= {
        "Everything", "System", "Other browsers", "AI chat", "Games", "Social networks", "Video streaming", "Education", "Dev tools",
    }  # fmt: skip
    assert "YouTube" not in groups
    enabled = {n for n, g in groups.items() if any(p["enabled"] for p in g["policies"])}
    assert enabled == {"System", "Other browsers"}
    assert groups["Everything"]["seed_key"] == "all"
    assert [(m["kind"], m["value"]) for m in groups["Everything"]["matchers"]] == [("all", "*")]
    assert "youtube.com" in [m["value"] for m in groups["Video streaming"]["matchers"]]
    assert any(e["action"] == "llm" for p in groups["Video streaming"]["policies"] for e in p["schedule"])
    ai = {(m["kind"], m["value"]) for m in groups["AI chat"]["matchers"]}
    assert {("process", "claude"), ("process", "codex"), ("app", "ai.opencode.desktop")} <= ai


def test_deleted_seed_group_stays_deleted_on_restart(
    parent: TestClient, st: AppState, clock: FrozenClock
) -> None:
    from pcserver.app import create_app
    from pcserver.seed import seed

    streaming = next(g for g in parent.get("/api/groups").json() if g["seed_key"] == "streaming")
    assert parent.delete(f"/api/groups/{streaming['id']}").status_code == 204
    # Simulate container restart / update on the same database.
    restarted = create_app(st.config, clock=clock, llm_client=None, background=False)
    restarted.state.pc.engine.dispose()
    names = {g["name"] for g in parent.get("/api/groups").json()}
    assert "Video streaming" not in names
    # Explicit `pc-admin seed` (`force=True`) restores missing default groups.
    with session_scope(st.sessions) as db:
        created = seed(db, clock.now(), force=True)
    assert created == ["Video streaming"]
    assert "Video streaming" in {g["name"] for g in parent.get("/api/groups").json()}


def test_process_matchers_and_config(
    parent: TestClient, published: list[tuple[str, str, dict[str, Any]]]
) -> None:
    kid = add_kid(parent)
    did, tok = pair_device(parent, kid["id"])
    cfg = parent.get("/api/device/v1/config", headers=bearer(tok)).json()
    assert [p["name"] for p in cfg["processes"]] == ["claude", "codex", "opencode"]
    g = parent.post("/api/groups", json={"name": "Shell AI", "color": "#000"}).json()
    published.clear()
    m = parent.post(
        f"/api/groups/{g['id']}/matchers",
        json={"kind": "process", "value": "/usr/bin/Aider", "label": "Aider"},
    ).json()
    assert m["value"] == "aider"
    cfg2 = parent.get("/api/device/v1/config", headers=bearer(tok)).json()
    assert cfg2["config_version"] == cfg["config_version"] + 1
    assert {"name": "aider", "label": "Aider"} in cfg2["processes"]
    assert (f"device:{did}", "config_changed", {"config_version": cfg2["config_version"]}) in published
    # Other matcher kinds do not change the device config.
    parent.post(f"/api/groups/{g['id']}/matchers", json={"kind": "domain", "value": "aider.chat"})
    assert (
        parent.get("/api/device/v1/config", headers=bearer(tok)).json()["config_version"]
        == cfg2["config_version"]
    )
    policy = {"schedule": [{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "block"}]}
    assert parent.post(f"/api/groups/{g['id']}/policies", json=policy).status_code == 201
    subj = {"kind": "app", "bundle_id": "com.mitchellh.ghostty", "app_name": "Ghostty", "process": "aider"}
    r = parent.post("/api/device/v1/check", json={"subject": subj}, headers=bearer(tok)).json()
    assert (r["subject_key"], r["decision"]) == ("app:com.mitchellh.ghostty/aider", "block")
    plain = {"kind": "app", "bundle_id": "com.mitchellh.ghostty", "app_name": "Ghostty"}
    assert (
        parent.post("/api/device/v1/check", json={"subject": plain}, headers=bearer(tok)).json()["decision"]
        == "allow"
    )
    assert parent.delete(f"/api/groups/{g['id']}").status_code == 204
    cfg3 = parent.get("/api/device/v1/config", headers=bearer(tok)).json()
    assert cfg3["config_version"] == cfg2["config_version"] + 1
    assert "aider" not in [p["name"] for p in cfg3["processes"]]


def test_groups_matchers_policies(
    parent: TestClient, published: list[tuple[str, str, dict[str, Any]]]
) -> None:
    kid = add_kid(parent)
    other = add_kid(parent, "Bob")
    did, tok = pair_device(parent, kid["id"])
    r = parent.post(
        "/api/groups",
        json={
            "name": "Chess",
            "color": "#000",
            "matchers": [{"kind": "domain", "value": "https://www.Lichess.org/x"}],
        },
    )
    assert r.status_code == 201
    g = r.json()
    assert g["matchers"][0]["value"] == "www.lichess.org"
    assert parent.post("/api/groups", json={"name": "Chess"}).status_code == 409
    m = parent.post(f"/api/groups/{g['id']}/matchers", json={"kind": "domain", "value": "chess.com"}).json()
    assert (
        parent.post(
            f"/api/groups/{g['id']}/matchers", json={"kind": "domain", "value": "chess.com"}
        ).status_code
        == 409
    )
    assert (
        parent.patch(f"/api/matchers/{m['id']}", json={"kind": "domain", "value": "lichess.org"}).status_code
        == 200
    )
    published.clear()
    p = parent.post(
        f"/api/groups/{g['id']}/policies",
        json={
            "all_kids": False,
            "kid_ids": [kid["id"]],
            "schedule": [{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "block"}],
        },
    )
    assert p.status_code == 201
    assert (f"device:{did}", "invalidate_cache", {"all": True}) in published
    subj = {"kind": "web", "url": "https://lichess.org/abc", "title": "Chess"}
    assert (
        parent.post("/api/device/v1/check", json={"subject": subj}, headers=bearer(tok)).json()["decision"]
        == "block"
    )
    # Preview for another kid: not in the policy.
    pv = parent.post(f"/api/kids/{other['id']}/preview", json={"subject": subj}).json()
    assert pv["decision"] == "allow" and pv["trace"]["groups"] == [{"id": g["id"], "name": "Chess"}]
    # Toggle off, replace, validation.
    pid = p.json()["id"]
    assert parent.patch(f"/api/policies/{pid}", json={"enabled": False}).json()["enabled"] is False
    assert (
        parent.post("/api/device/v1/check", json={"subject": subj}, headers=bearer(tok)).json()["decision"]
        == "allow"
    )
    bad = {"limits": [{"period": "day"}]}
    assert parent.put(f"/api/policies/{pid}", json=bad).status_code == 400
    assert (
        parent.put(
            f"/api/policies/{pid}", json={"schedule": [{"start": "25:00", "end": "01:00", "action": "block"}]}
        ).status_code
        == 400
    )
    assert (
        parent.put(f"/api/policies/{pid}", json={"all_kids": False, "kid_ids": ["nope"]}).status_code == 400
    )
    ok = parent.put(
        f"/api/policies/{pid}", json={"limits": [{"period": "week", "block_after_minutes": 60}]}
    ).json()
    assert ok["schedule"] == [] and ok["limits"][0]["period"] == "week" and ok["all_kids"] is True
    assert parent.delete(f"/api/policies/{pid}").status_code == 204
    assert parent.delete(f"/api/matchers/{m['id']}").status_code == 204
    assert parent.delete(f"/api/groups/{g['id']}").status_code == 204
    assert parent.get(f"/api/groups/{g['id']}").status_code == 404


def test_settings(parent: TestClient, published: list[tuple[str, str, dict[str, Any]]]) -> None:
    kid = add_kid(parent)
    did, tok = pair_device(parent, kid["id"])
    s = parent.get("/api/settings").json()
    assert s["timezone"] == "UTC" and s["default_web_action"] == "allow" and s["llm_configured"] is True
    assert len(s["vapid_public_key"]) > 80
    assert parent.patch("/api/settings", json={"timezone": "Mars/Base"}).status_code == 400
    r = parent.patch(
        "/api/settings",
        json={"timezone": "Europe/Paris", "offline_default_action": "block", "default_web_action": "llm"},
    )
    assert r.json()["timezone"] == "Europe/Paris"
    assert (f"device:{did}", "config_changed", {"config_version": 2}) in published
    assert (
        parent.get("/api/device/v1/config", headers=bearer(tok)).json()["offline_default_action"] == "block"
    )


def usage(
    client: TestClient,
    tok: str,
    subject: dict[str, Any],
    start: Any,
    minutes: float,
    sid: str,
    open_: bool = False,
) -> None:
    seg = {
        "id": sid,
        "subject": subject,
        "started_at": fmt_ts(start),
        "ended_at": fmt_ts(start + timedelta(minutes=minutes)),
        "open": open_,
    }
    assert (
        client.post("/api/device/v1/usage", json={"segments": [seg]}, headers=bearer(tok)).status_code == 200
    )


ROBER = {
    "kind": "web",
    "url": "https://www.youtube.com/watch?v=r1",
    "title": "Glitter bomb - YouTube",
    "meta": {
        "site": "youtube",
        "page": "watch",
        "video_id": "r1",
        "channel_id": "UCrober",
        "channel_name": "Mark Rober",
    },
}
FIGMA = {"kind": "app", "bundle_id": "com.figma.Desktop", "app_name": "Figma"}
LICHESS = {"kind": "web", "url": "https://lichess.org/abc", "title": "Chess game"}


def test_timeline_windows_new_tab_and_live_folding(parent: TestClient, clock: FrozenClock) -> None:
    kid = add_kid(parent)
    _d, tok = pair_device(parent, kid["id"])
    t = clock.now() - timedelta(minutes=30)
    preview = {"kind": "app", "bundle_id": "com.apple.Preview", "app_name": "Preview"}
    usage(parent, tok, {**preview, "window_title": "Maths.pdf"}, t, 3, "w1")
    usage(parent, tok, {**preview, "window_title": "Maths.pdf"}, t + timedelta(minutes=3), 1, "w2")
    usage(parent, tok, {**preview, "window_title": "Lego.pdf"}, t + timedelta(minutes=4), 2, "w3")
    usage(
        parent,
        tok,
        {"kind": "web", "url": "chrome://newtab/", "title": "New Tab"},
        t + timedelta(minutes=6),
        1,
        "n1",
    )
    usage(parent, tok, ROBER, t + timedelta(minutes=7), 10, "r1")

    def challenge(i: int, minute: int) -> None:
        body = {
            "id": f"00000000-0000-4000-8000-00000000000{i}",
            "subject": ROBER,
            "choice": "continue",
            "at": fmt_ts(t + timedelta(minutes=minute)),
            "sent_at": fmt_ts(clock.now()),
        }
        assert (
            parent.post("/api/device/v1/challenge-responses", json=body, headers=bearer(tok)).status_code
            == 204
        )

    for i, m in enumerate((9, 10, 11)):
        challenge(i, m)

    tl = parent.get(f"/api/kids/{kid['id']}/timeline").json()["entries"]
    act = [
        (e["subject"]["label"], e["subject"]["window_title"], e["seconds"])
        for e in tl
        if e["type"] == "activity"
    ]
    assert act == [
        ("Glitter bomb (Mark Rober)", None, 600),
        ("Preview", "Lego.pdf", 120),
        ("Preview", "Maths.pdf", 240),
    ]
    ch = [e for e in tl if e["type"] == "challenge"]
    assert len(ch) == 1 and ch[0]["count"] == 3

    stats = parent.get(f"/api/kids/{kid['id']}/stats").json()
    assert all(s["subject"]["url"] != "chrome://newtab/" for s in stats["top_subjects"])

    # Live: challenges during the visit fold into its row.
    recent = parent.get("/api/live/snapshot").json()["kids"][0]["recent"]
    assert [e["type"] for e in recent] == ["activity"] * 3

    challenge(3, 25)  # after the visit: the collapsed entry stays
    recent = parent.get("/api/live/snapshot").json()["kids"][0]["recent"]
    assert [(e["type"], e.get("count")) for e in recent][:2] == [("challenge", 4), ("activity", None)]


def test_timeline_stats_unknown(parent: TestClient, clock: FrozenClock, st: AppState) -> None:
    kid = add_kid(parent)
    _d, tok = pair_device(parent, kid["id"])
    t = clock.now() - timedelta(hours=2)
    usage(parent, tok, ROBER, t, 10, "a1")
    usage(parent, tok, ROBER, t + timedelta(minutes=10, seconds=30), 5, "a2")  # merged (gap 30 s)
    usage(parent, tok, FIGMA, t + timedelta(minutes=16), 20, "a3")
    usage(parent, tok, LICHESS, t + timedelta(minutes=36), 0.05, "a4")  # 3 s: hidden
    usage(parent, tok, LICHESS, t + timedelta(minutes=40), 8, "a5")
    usage(parent, tok, ROBER, t + timedelta(minutes=50), 5, "a6")  # gap > 120 s: new entry
    parent.post(
        "/api/device/v1/check",
        json={"subject": {"kind": "app", "bundle_id": "com.apple.Safari"}},
        headers=bearer(tok),
    )
    parent.post(
        "/api/device/v1/check",
        json={"subject": {"kind": "app", "bundle_id": "com.apple.Safari"}},
        headers=bearer(tok),
    )

    tl = parent.get(f"/api/kids/{kid['id']}/timeline").json()
    act = [e for e in tl["entries"] if e["type"] == "activity"]
    assert [(e["subject"]["label"], e["seconds"]) for e in act] == [
        ("Glitter bomb (Mark Rober)", 300),
        ("Chess game", 480),
        ("Figma", 1200),
        ("Glitter bomb (Mark Rober)", 900),
    ]
    assert act[-1]["subject"]["youtube"]["channel_name"] == "Mark Rober"
    assert [g["name"] for g in act[-1]["subject"]["groups"]] == ["Video streaming"]
    dec = [e for e in tl["entries"] if e["type"] == "decision"]
    assert len(dec) == 1 and dec[0]["count"] == 2 and dec[0]["decision"] == "block"
    assert tl["from"] == "2026-12-03T00:00:00.000Z"
    detail = parent.get(f"/api/checks/{dec[0]['id']}").json()
    assert detail["trace"]["groups"][0]["name"] == "Other browsers"

    stats = parent.get(f"/api/kids/{kid['id']}/stats").json()
    assert stats["total_seconds"] == 900 + 1200 + 3 + 480 + 300
    assert {g["name"]: g["seconds"] for g in stats["by_group"]} == {"Video streaming": 1200}
    assert stats["by_app"] == [{"bundle_id": "com.figma.Desktop", "name": "Figma", "seconds": 1200}]
    assert stats["by_site"][0] == {"host": "youtube.com", "seconds": 1200}
    assert stats["by_youtube_channel"] == [
        {"channel_id": "UCrober", "channel_name": "Mark Rober", "seconds": 1200}
    ]
    assert stats["by_day"] == [{"date": "2026-12-03", "seconds": stats["total_seconds"]}]
    week = parent.get(
        f"/api/kids/{kid['id']}/stats", params={"from": "2026-11-30T00:00:00Z", "to": "2026-12-07T00:00:00Z"}
    ).json()
    assert len(week["by_day"]) == 7 and week["total_seconds"] == stats["total_seconds"]
    assert (
        parent.get(
            f"/api/kids/{kid['id']}/stats",
            params={"from": "2026-12-04T00:00:00Z", "to": "2026-12-03T00:00:00Z"},
        ).status_code
        == 400
    )

    unk = parent.get("/api/unknown").json()
    assert {(u["matcher"]["kind"], u["matcher"]["value"], u["seconds"]) for u in unk} == {
        ("app", "com.figma.Desktop", 1200),
        ("youtube_channel", "UCrober", 1200),
        ("domain", "lichess.org", 483),
    }
    assert unk[2]["example"] == "Chess game"
    assert {u["matcher"]["value"]: u["visits"] for u in unk} == {
        "com.figma.Desktop": 1,
        "UCrober": 2,  # a1 + a2 merge
        "lichess.org": 2,
    }
    # Classify: it leaves the list.
    figma = next(u["matcher"] for u in unk if u["matcher"]["kind"] == "app")
    parent.post(f"/api/groups/{group_id(parent, 'Dev tools')}/matchers", json=figma)
    assert [u["matcher"]["value"] for u in parent.get("/api/unknown").json()] == ["UCrober", "lichess.org"]

    # Ignore: it moves to the ignored list. Adding it to a group clears the ignore.
    chess = next(u["matcher"] for u in unk if u["matcher"]["kind"] == "domain")
    assert parent.post("/api/unknown/ignore", json={"matchers": [chess, chess]}).status_code == 204
    assert [u["matcher"]["value"] for u in parent.get("/api/unknown").json()] == ["UCrober"]
    ign = parent.get("/api/unknown", params={"ignored": "true"}).json()
    assert [(u["matcher"]["value"], u["seconds"]) for u in ign] == [("lichess.org", 483)]
    assert parent.post("/api/unknown/unignore", json={"matchers": [chess]}).status_code == 204
    assert parent.get("/api/unknown", params={"ignored": "true"}).json() == []
    parent.post("/api/unknown/ignore", json={"matchers": [chess]})
    parent.post(f"/api/groups/{group_id(parent, 'Dev tools')}/matchers", json=chess)
    with session_scope(st.sessions) as db:
        assert db.scalar(select(func.count()).select_from(IgnoredItem)) == 0


def test_live_snapshot_and_stream(app: Any, st: AppState, clock: FrozenClock) -> None:
    with TestClient(app) as tc:
        login(tc, st)
        kid = add_kid(tc)
        _d, tok = pair_device(tc, kid["id"])
        usage(tc, tok, ROBER, clock.now() - timedelta(minutes=3), 3, "l1", open_=True)
        snap = tc.get("/api/live/snapshot").json()
        k = snap["kids"][0]
        assert k["current"]["subject"]["key"] == "web:https://www.youtube.com/watch?v=r1"
        assert k["current"]["seconds"] == 180 and k["today_seconds"] == 180
        assert k["devices"][0]["status"] == "online"
        assert k["recent"][0]["type"] == "activity"
        cookies = dict(tc.cookies)
    st.sse_ping_seconds = 0.3
    with (
        LiveServer(app) as base,
        httpx.Client(base_url=base, timeout=10, cookies=cookies) as h,
        h.stream("GET", "/api/live") as s,
    ):
        lines = s.iter_lines()
        ev = read_sse(lines, 1)
        assert ev[0][0] == "snapshot" and ev[0][1]["kids"][0]["kid"]["name"] == "Alice"
        clock.advance(seconds=10)
        usage(h, tok, FIGMA, clock.now() - timedelta(seconds=5), 5 / 60, "l2", open_=True)  # type: ignore[arg-type]
        h.post("/api/device/v1/access-requests", json={"id": "q1", "subject": FIGMA}, headers=bearer(tok))
        evs = read_sse(lines, 2)
        names = [e for e, _ in evs]
        assert "request" in names and "activity" in names
        act = next(d for e, d in evs if e == "activity")
        assert act["current"]["subject"]["label"] == "Figma"


def test_push_key_and_mobileconfig(parent: TestClient) -> None:
    assert len(parent.get("/api/push/key").json()["public_key"]) == 87
    r = parent.get("/api/chrome-policy.mobileconfig")
    assert r.headers["content-type"] == "application/x-apple-aspen-config"
    prof = plistlib.loads(r.content)
    chrome = prof["PayloadContent"][0]
    assert chrome["PayloadType"] == "com.google.Chrome"
    assert chrome["IncognitoModeAvailability"] == 1
    assert chrome["BrowserGuestModeEnabled"] is False
    assert chrome["BrowserAddPersonEnabled"] is False
    assert chrome["ExtensionDeveloperModeSettings"] == 0


def test_chrome_profile_installs_store_extension(client: TestClient) -> None:
    chrome = plistlib.loads(client.get("/api/chrome-policy.mobileconfig").content)["PayloadContent"][0]
    assert chrome["ExtensionInstallForcelist"] == [
        "pdpmlknfdjomcnfcjofgmcblfipjiado;https://clients2.google.com/service/update2/crx"
    ]


def test_static_spa_and_updates(client: TestClient, st: AppState) -> None:
    assert "running" in client.get("/").text  # no build: placeholder
    web = st.config.web_dist
    assert web is not None
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("<html>app</html>")
    (web / "assets" / "a.js").write_text("x")
    assert client.get("/kids/123").text == "<html>app</html>"
    r = client.get("/assets/a.js")
    assert r.text == "x" and "immutable" in r.headers["cache-control"]
    assert client.get("/assets/missing.js").status_code == 404
    assert client.get("/api/nope").status_code == 404
    up = st.config.data_dir / "updates" / "macos"
    up.mkdir(parents=True)
    (up / "appcast.xml").write_text("<rss/>")
    r = client.get("/updates/macos/appcast.xml")
    assert r.text == "<rss/>" and r.headers["content-type"].startswith("application/xml")
    assert client.get("/updates/macos/latest.zip", follow_redirects=False).status_code == 404
    (up / "appcast.xml").write_text(
        '<rss xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle"><channel>'
        '<item><sparkle:version>9</sparkle:version><enclosure url="A-9.zip"/></item>'
        '<item><sparkle:version>12</sparkle:version><enclosure url="A-12.zip"/></item>'
        '<item><enclosure url="A-10.zip" sparkle:version="10"/></item>'
        "</channel></rss>"
    )
    r = client.get("/updates/macos/latest.zip", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/updates/macos/A-12.zip"
    r = client.get("/install.sh")
    assert r.status_code == 200 and r.text.startswith("#!/bin/bash")
    assert f"BASE={st.config.public_url}" in r.text
    assert 'defaults write "$DOMAIN" last_server_url -string "$BASE"' in r.text
    assert client.get("/api/chrome-policy.mobileconfig").status_code == 200
    assert client.get("/updates/../app.db").status_code == 404
    assert client.get("/updates/macos/%2e%2e/%2e%2e/app.db").status_code == 404
    assert client.get("/healthz").json() == {"ok": True}


def test_official_mac_feed(tmp_path: Path, clock: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from pcserver import static
    from pcserver.app import create_app

    feed = (
        b'<rss xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle"><channel>'
        b'<item><sparkle:version>70</sparkle:version><enclosure url="https://gh.test/d/mac-70/G-70.zip"/></item>'
        b"</channel></rss>"
    )
    calls: list[str] = []

    async def fake_fetch(url: str) -> bytes:
        calls.append(url)
        if len(calls) > 1:
            raise httpx.ConnectError("down")
        return feed

    monkeypatch.setattr(static, "fetch_upstream", fake_fetch)
    monkeypatch.setattr(static, "UPSTREAM_TTL", 0.0)
    cfg = Config(
        data_dir=tmp_path / "data", web_dist=tmp_path / "web", mac_appcast_url="https://gh.test/appcast.xml"
    )
    with TestClient(create_app(cfg, clock, background=False)) as c:
        r = c.get("/updates/macos/appcast.xml")
        assert r.status_code == 200 and r.content == feed
        r = c.get("/updates/macos/latest.zip", follow_redirects=False)  # fetch fails: the last copy stays
        assert r.status_code == 302 and r.headers["location"] == "https://gh.test/d/mac-70/G-70.zip"
        up = cfg.data_dir / "updates" / "macos"
        up.mkdir(parents=True, exist_ok=True)
        (up / "appcast.xml").write_text("<rss/>")  # own builds win
        assert c.get("/updates/macos/appcast.xml").text == "<rss/>"
    assert calls == ["https://gh.test/appcast.xml"] * 2


def test_appcast_refresh_bypasses_cache(
    tmp_path: Path, clock: FrozenClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pcserver import static
    from pcserver.app import create_app
    from pcserver.config import Config

    calls = 0

    async def fake_fetch(_url: str) -> bytes:
        nonlocal calls
        calls += 1
        return f"<rss><channel><item><title>{calls}</title></item></channel></rss>".encode()

    monkeypatch.setattr(static, "fetch_upstream", fake_fetch)
    monkeypatch.setattr(static, "UPSTREAM_TTL", 300.0)
    cfg = Config(
        data_dir=tmp_path / "data", web_dist=tmp_path / "web", mac_appcast_url="https://gh.test/appcast.xml"
    )
    with TestClient(create_app(cfg, clock, background=False)) as c:
        assert "<title>1</title>" in c.get("/updates/macos/appcast.xml").text
        assert "<title>1</title>" in c.get("/updates/macos/appcast.xml").text
        assert "<title>2</title>" in c.get("/updates/macos/appcast.xml?refresh=1").text
    assert calls == 2


def test_openapi_is_current(app: Any) -> None:
    """server/openapi.json must match the code: run `make openapi`."""
    import json

    committed = json.loads((Path(__file__).parents[1] / "openapi.json").read_text())
    assert app.openapi() == committed


def test_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PUBLIC_URL", "https://pc.example.org")
    monkeypatch.setenv("PC_NO_DOTENV", "1")
    admin(["invite", "--name", "Vincent"])
    out = capsys.readouterr().out.strip()
    assert out.startswith("https://pc.example.org/invite/") and len(out) > 60
    admin(["adults"])
    assert capsys.readouterr().out == ""
    monkeypatch.setenv("PC_DEV", "1")
    admin(["demo-seed"])
    assert "Alice, Leo" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        admin(["demo-seed"])
    admin(["devices"])
    assert "Alice MacBook Air" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        admin(["revoke", "Nobody"])


def test_demo_data_serves_all_views(parent: TestClient, st: AppState, clock: FrozenClock) -> None:
    with session_scope(st.sessions) as db:
        demo_seed(db, clock.now())
    st.invalidate_rules()
    kids = parent.get("/api/kids").json()
    assert [k["name"] for k in kids] == ["Alice", "Leo"]
    snap = parent.get("/api/live/snapshot").json()
    assert all(k["current"] is not None for k in snap["kids"])
    assert len(snap["pending_requests"]) == 2
    leo = next(k for k in snap["kids"] if k["kid"]["name"] == "Leo")
    assert leo["devices"][0]["extension"]["status"] == "missing"
    for k in kids:
        tl = parent.get(f"/api/kids/{k['id']}/timeline").json()["entries"]
        assert {e["type"] for e in tl} >= {"activity"}
        st_ = parent.get(
            f"/api/kids/{k['id']}/stats", params={"from": fmt_ts(clock.now() - timedelta(days=7))}
        ).json()
        assert st_["total_seconds"] > 3600 and st_["by_youtube_channel"]
    assert parent.get("/api/unknown").json()
    assert parent.get("/api/requests").json()


def test_config_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLIC_URL", "https://pc.example.org/")
    c = Config.from_env()
    assert (c.public_url, c.rp_id, c.origin, c.secure_cookies) == (
        "https://pc.example.org",
        "pc.example.org",
        "https://pc.example.org",
        True,
    )


def test_unpair_request_and_re_pair(
    parent: TestClient,
    published: list[tuple[str, str, dict[str, Any]]],
    pushes: Any,
    llm: Any,
) -> None:
    kid = add_kid(parent)
    did, tok = pair_device(parent, kid["id"])
    # Subscribe push so access_request_payload is tested too.
    parent.post(
        "/api/push/subscriptions",
        json={"endpoint": "https://push.test/1", "keys": {"p256dh": "k", "auth": "a"}},
    )
    unpair_subj = {"kind": "app", "bundle_id": "guardian.unpair", "app_name": "Unpair Mac"}
    r = parent.post(
        "/api/device/v1/access-requests",
        json={"id": "req-unpair-1", "subject": unpair_subj},
        headers=bearer(tok),
    )
    assert r.status_code == 201
    assert any("unpair" in p["title"].lower() for p in pushes)

    # Deny keeps the device paired.
    denied = parent.post("/api/requests/req-unpair-1/deny", json={"reason": "Keep protection on"}).json()
    assert denied["status"] == "denied" and denied["resolution_reason"] == "Keep protection on"
    assert parent.get("/api/device/v1/config", headers=bearer(tok)).status_code == 200
    assert not llm.memory_calls  # system requests do not pollute AI memory

    # New unpair request, then approve.
    r2 = parent.post(
        "/api/device/v1/access-requests",
        json={"id": "req-unpair-2", "subject": unpair_subj},
        headers=bearer(tok),
    )
    assert r2.status_code == 201
    published.clear()
    approved = parent.post("/api/requests/req-unpair-2/approve", json={}).json()
    assert approved["status"] == "approved" and approved["grant"] is None
    assert (f"device:{did}", "unpaired", {}) in published
    assert parent.get("/api/device/v1/config", headers=bearer(tok)).status_code == 401
    dev = parent.get(f"/api/devices/{did}").json()
    assert dev["status"] == "unpaired" and dev["paired_at"] is not None

    # Generate a new pairing code for the unpaired device: pairing_expires_at is exposed and clears on re-pair.
    code_res = parent.post(f"/api/devices/{did}/pairing-code").json()
    assert code_res["code"] and code_res["device"]["pairing_expires_at"] == code_res["expires_at"]
    dev_waiting = parent.get(f"/api/devices/{did}").json()
    assert dev_waiting["status"] == "unpaired"
    assert dev_waiting["pairing_expires_at"] == code_res["expires_at"]

    paired = parent.post(
        "/api/device/v1/pair",
        json={"code": code_res["code"], "platform": "macos", "os_version": "15.2", "client_version": "1.0"},
    )
    assert paired.status_code == 200
    dev_after = parent.get(f"/api/devices/{did}").json()
    assert dev_after["status"] == "online" and dev_after["pairing_expires_at"] is None


def test_self_host_is_exempt_from_llm(
    parent: TestClient, st: AppState, llm: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(st.config, "public_url", "https://guardian.opendle.build")
    st.invalidate_rules()
    parent.patch("/api/settings", json={"default_web_action": "llm"})
    llm.answer = ("block_ask", "Ask a parent.", "Unfamiliar install page.")
    kid = add_kid(parent)
    _did, tok = pair_device(parent, kid["id"])
    r = parent.post(
        "/api/device/v1/check",
        json={
            "subject": {
                "kind": "web",
                "url": "https://guardian.opendle.build/install",
                "title": "Guardian",
            }
        },
        headers=bearer(tok),
    ).json()
    assert r["decision"] == "allow" and r["source"] == "rule"
    assert len(llm.calls) == 0


def test_always_allow_always_block_and_ai_memory(parent: TestClient, llm: Any) -> None:
    set_policy(
        parent,
        "Video streaming",
        schedule=[{"weekdays": 127, "start": "00:00", "end": "00:00", "action": "llm"}],
    )
    kid1 = add_kid(parent, name="Alice")
    kid2 = add_kid(parent, name="Bob")
    _did, tok = pair_device(parent, kid1["id"])
    llm.answer = ("block", "Not now.", "Blocked by AI.")

    yt = {
        "kind": "web",
        "url": "https://www.youtube.com/watch?v=mr1",
        "title": "Glitter Bomb - YouTube",
        "meta": {
            "site": "youtube",
            "page": "watch",
            "video_id": "mr1",
            "channel_id": "UCY1kMZp36IQSyNx_9h4mpCg",
            "channel_name": "Mark Rober",
        },
    }
    assert (
        parent.post("/api/device/v1/check", json={"subject": yt}, headers=bearer(tok)).json()["decision"]
        == "block"
    )

    # Kid asks for access; parent clicks Always allow for the channel with a reason (saved to all kids by default).
    parent.post(
        "/api/device/v1/access-requests",
        json={"id": "req-mr", "subject": yt, "message": "Science video"},
        headers=bearer(tok),
    )
    approved = parent.post(
        "/api/requests/req-mr/approve",
        json={
            "always": True,
            "scope": {"kind": "youtube_channel", "value": "UCY1kMZp36IQSyNx_9h4mpCg"},
            "reason": "Mark Rober is great science content",
        },
    ).json()
    assert approved["status"] == "approved"
    assert approved["permanent_action"] == "allow"
    assert approved["resolution_reason"] == "Mark Rober is great science content"
    assert approved["grant"] is None

    # Channel is now always allowed, overriding Video streaming's LLM rule!
    llm.calls.clear()
    chk = parent.post("/api/device/v1/check", json={"subject": yt}, headers=bearer(tok)).json()
    assert chk["decision"] == "allow" and chk["source"] == "rule"
    assert len(llm.calls) == 0

    # Global learned summary was updated.
    settings = parent.get("/api/settings").json()
    assert "Mark Rober" in settings["learned_summary"]
    assert "great science content" in settings["learned_summary"]

    # Another request denied with Always block and saved only to kid1.
    site = {"kind": "web", "url": "https://brainrot.example/home", "title": "Brainrot"}
    parent.post(
        "/api/device/v1/access-requests",
        json={"id": "req-br", "subject": site},
        headers=bearer(tok),
    )
    denied = parent.post(
        "/api/requests/req-br/deny",
        json={
            "always": True,
            "scope": {"kind": "domain", "value": "brainrot.example"},
            "reason": "Too distracting",
            "remember_all_kids": False,
            "remember_kid_ids": [kid1["id"]],
        },
    ).json()
    assert denied["status"] == "denied"
    assert denied["permanent_action"] == "block"
    assert denied["resolution_reason"] == "Too distracting"
    assert (
        parent.post("/api/device/v1/check", json={"subject": site}, headers=bearer(tok)).json()["decision"]
        == "block"
    )
    k1 = parent.get(f"/api/kids/{kid1['id']}").json()
    k2 = parent.get(f"/api/kids/{kid2['id']}").json()
    assert "Too distracting" in k1["learned_summary"]
    assert k2["learned_summary"] == ""

    # Next LLM check receives both global and kid learned_preferences.
    other_yt = {
        "kind": "web",
        "url": "https://www.youtube.com/watch?v=other",
        "title": "Other - YouTube",
        "meta": {"site": "youtube", "page": "watch", "video_id": "other", "channel_id": "UCother"},
    }
    parent.post("/api/device/v1/check", json={"subject": other_yt}, headers=bearer(tok))
    assert llm.calls[-1]["learned_preferences"] == settings["learned_summary"]
    assert llm.calls[-1]["kid"]["learned_preferences"] == k1["learned_summary"]


def test_long_url_matcher_always_allow_and_list_groups(parent: TestClient, st: AppState) -> None:
    kid = add_kid(parent, name="Alice")
    _did, tok = pair_device(parent, kid["id"])
    long_url = "https://www.google.com/search?q=IR+turret&pad=" + ("x" * 900)
    long_title = "Very long page title " + ("t" * 400)
    subj = {"kind": "web", "url": long_url, "title": long_title}
    parent.post(
        "/api/device/v1/access-requests",
        json={"id": "req-long-url", "subject": subj},
        headers=bearer(tok),
    )
    res = parent.post(
        "/api/requests/req-long-url/approve",
        json={"always": True, "scope": {"kind": "subject", "value": f"web:{long_url}"}},
    )
    assert res.status_code == 200

    groups = parent.get("/api/groups")
    assert groups.status_code == 200
    always = next(g for g in groups.json() if g["seed_key"] == "always_allow")
    m = next(x for x in always["matchers"] if x["value"] == long_url)
    assert m["kind"] == "url_prefix"
    assert m["label"] == long_title[:300]

    # Direct POST /api/groups/{id}/matchers also accepts URLs up to 2000 chars.
    url_2000 = "https://example.com/" + ("p" * 1980)
    assert len(url_2000) == 2000
    added = parent.post(
        f"/api/groups/{always['id']}/matchers",
        json={"kind": "url_prefix", "value": url_2000, "label": "Long"},
    )
    assert added.status_code == 201
    assert added.json()["value"] == url_2000

    # Output serialization must never 500 even if an existing DB row exceeds MatcherIn limits.
    oversized = "https://example.com/" + ("z" * 2500)
    with session_scope(st.sessions) as db:
        db.add(Matcher(group_id=always["id"], kind="url_prefix", value=oversized, label="L" * 400))
        db.commit()
    after = parent.get("/api/groups")
    assert after.status_code == 200
    always2 = next(g for g in after.json() if g["seed_key"] == "always_allow")
    assert any(x["value"] == oversized for x in always2["matchers"])
