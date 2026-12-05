"""`pc-admin`: admin commands. Works on the database in DATA_DIR (safe while the server runs)."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .auth.sessions import create_invite
from .clock import Clock
from .config import Config, load_env_files
from .db import make_engine, make_sessionmaker, session_scope
from .device.alerts import device_status
from .migrate import upgrade
from .models import Adult, AuthSession, Device, Kid, Passkey
from .rules.service import get_settings
from .seed import seed


def _db(cfg: Config) -> Callable[[], Session]:
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    upgrade(cfg.db_url)
    return make_sessionmaker(make_engine(cfg.db_url))


def _find_adult(db: Session, ref: str) -> Adult:
    a = db.get(Adult, ref)
    if a is None:
        rows = db.scalars(select(Adult).where(func.lower(Adult.name) == ref.lower())).all()
        if len(rows) > 1:
            sys.exit(f"Many adults are named {ref!r}. Use the ID.")
        a = rows[0] if rows else None
    if a is None:
        sys.exit(f"No adult {ref!r}.")
    return a


def cmd_invite(cfg: Config, args: argparse.Namespace) -> None:
    sessions = _db(cfg)
    with session_scope(sessions) as db:  # type: ignore[arg-type]
        seed(db, Clock().now())
        inv, token = create_invite(db, args.name, Clock().now())
        print(f"{cfg.public_url}/invite/{token}")
        print(f"Valid until {inv.expires_at:%Y-%m-%d %H:%M} UTC. One use.", file=sys.stderr)


def cmd_login(cfg: Config, args: argparse.Namespace) -> None:
    """Print a one-time sign-in link for an existing adult (useful over plain HTTP)."""
    with session_scope(_db(cfg)) as db:  # type: ignore[arg-type]
        a = _find_adult(db, args.adult)
        inv, token = create_invite(db, a.name, Clock().now(), adult_id=a.id)
        print(f"{cfg.public_url}/invite/{token}")
        print(f"Valid until {inv.expires_at:%Y-%m-%d %H:%M} UTC. One use.", file=sys.stderr)


def cmd_adults(cfg: Config, _args: argparse.Namespace) -> None:
    with session_scope(_db(cfg)) as db:  # type: ignore[arg-type]
        for a in db.scalars(select(Adult).order_by(Adult.created_at)):
            keys = db.scalar(select(func.count()).select_from(Passkey).where(Passkey.adult_id == a.id))
            sess = db.scalar(
                select(func.count()).select_from(AuthSession).where(AuthSession.adult_id == a.id)
            )
            print(f"{a.id}  {a.name:<20} passkeys={keys} sessions={sess} created={a.created_at:%Y-%m-%d}")


def cmd_revoke(cfg: Config, args: argparse.Namespace) -> None:
    """Remove an adult: passkeys, sessions and push subscriptions go too."""
    with session_scope(_db(cfg)) as db:  # type: ignore[arg-type]
        a = _find_adult(db, args.adult)
        name = a.name
        db.delete(a)
    print(f"Removed {name}.")


def cmd_logout(cfg: Config, args: argparse.Namespace) -> None:
    """End all sessions of an adult (passkeys stay)."""
    with session_scope(_db(cfg)) as db:  # type: ignore[arg-type]
        a = _find_adult(db, args.adult)
        n = 0
        for s in db.scalars(select(AuthSession).where(AuthSession.adult_id == a.id)):
            db.delete(s)
            n += 1
    print(f"Ended {n} sessions.")


def cmd_devices(cfg: Config, _args: argparse.Namespace) -> None:
    with session_scope(_db(cfg)) as db:  # type: ignore[arg-type]
        s = get_settings(db)
        now = Clock().now()
        for d in db.scalars(select(Device).order_by(Device.created_at)):
            kid = db.get(Kid, d.kid_id)
            seen = f"{d.last_seen_at:%Y-%m-%d %H:%M}" if d.last_seen_at else "-"
            print(
                f"{d.id}  {kid.name if kid else '?':<10} {d.name:<24} {device_status(db, d, now, s.silent_after_minutes):<9} seen={seen} v={d.client_version or '-'}"
            )


def cmd_kids(cfg: Config, _args: argparse.Namespace) -> None:
    with session_scope(_db(cfg)) as db:  # type: ignore[arg-type]
        for k in db.scalars(select(Kid).order_by(Kid.created_at)):
            print(f"{k.id}  {k.name:<12} born={k.birthdate or '-'}")


def cmd_revoke_device(cfg: Config, args: argparse.Namespace) -> None:
    with session_scope(_db(cfg)) as db:  # type: ignore[arg-type]
        d = db.get(Device, args.device_id)
        if d is None:
            sys.exit("No such device.")
        d.revoked_at = Clock().now()
        d.pairing_code_hash = None
    print("Revoked. The app unpairs at its next request.")


def cmd_seed(cfg: Config, _args: argparse.Namespace) -> None:
    with session_scope(_db(cfg)) as db:  # type: ignore[arg-type]
        created = seed(db, Clock().now(), force=True)
    print("Created: " + (", ".join(created) or "nothing"))


def cmd_demo(cfg: Config, args: argparse.Namespace) -> None:
    if os.environ.get("PC_DEV") != "1" and not args.yes:
        sys.exit("demo-seed is for development. Set PC_DEV=1 or pass --yes.")
    from .demo import demo_seed

    with session_scope(_db(cfg)) as db:  # type: ignore[arg-type]
        seed(db, Clock().now())
        if db.scalar(select(func.count()).select_from(Kid)) and not args.force:
            sys.exit("Kids exist already. Pass --force to add demo kids anyway.")
        out = demo_seed(db, Clock().now())
    print(
        f"Demo: {', '.join(k['name'] for k in out['kids'])}; {out['segments']} segments, {out['checks']} checks."
    )


def cmd_vapid(cfg: Config, _args: argparse.Namespace) -> None:
    from .push.sender import ensure_vapid_keys

    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    print(ensure_vapid_keys(cfg.data_dir))


def main(argv: list[str] | None = None) -> None:
    load_env_files()
    p = argparse.ArgumentParser(prog="pc-admin", description="Guardian admin")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("invite", help="print a one-time link to register an adult (24 h)")
    s.add_argument("--name", required=True)
    s.set_defaults(fn=cmd_invite)
    s = sub.add_parser("login", help="print a one-time sign-in link for an existing adult (plain HTTP)")
    s.add_argument("adult")
    s.set_defaults(fn=cmd_login)
    sub.add_parser("adults", help="list adults").set_defaults(fn=cmd_adults)
    s = sub.add_parser("revoke", help="remove an adult (ID or name)")
    s.add_argument("adult")
    s.set_defaults(fn=cmd_revoke)
    s = sub.add_parser("logout", help="end all sessions of an adult (ID or name)")
    s.add_argument("adult")
    s.set_defaults(fn=cmd_logout)
    sub.add_parser("kids", help="list kids").set_defaults(fn=cmd_kids)
    sub.add_parser("devices", help="list devices with status").set_defaults(fn=cmd_devices)
    s = sub.add_parser("revoke-device", help="unpair a device")
    s.add_argument("device_id")
    s.set_defaults(fn=cmd_revoke_device)
    sub.add_parser("seed", help="add missing default groups").set_defaults(fn=cmd_seed)
    sub.add_parser("vapid-key", help="print the Web Push public key").set_defaults(fn=cmd_vapid)
    s = sub.add_parser("demo-seed", help="dev only: add 2 demo kids with a week of activity")
    s.add_argument("--yes", action="store_true", help="run without PC_DEV=1")
    s.add_argument("--force", action="store_true", help="run even if kids exist")
    s.set_defaults(fn=cmd_demo)
    args = p.parse_args(argv)
    args.fn(Config.from_env(), args)


if __name__ == "__main__":
    main()
