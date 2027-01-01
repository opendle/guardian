"""Web Push: VAPID keys in DATA_DIR, delivery to all adult subscriptions."""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..clock import Clock
from ..db import session_scope
from ..models import PushSubscription

if TYPE_CHECKING:
    from ..metrics import Metrics

log = logging.getLogger(__name__)

# (subscription_info, data, vapid_private_pem_path, claims) → HTTP status
Transport = Callable[[dict[str, Any], str, str, dict[str, str]], int]


def ensure_vapid_keys(data_dir: Path) -> str:
    """Create the VAPID key pair on first start. Returns the public key (base64url, uncompressed point)."""
    priv_path = data_dir / "vapid_private.pem"
    pub_path = data_dir / "vapid_public.txt"
    if not priv_path.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        priv_path.write_bytes(pem)
        priv_path.chmod(0o600)
        pub_path.unlink(missing_ok=True)
    if not pub_path.exists():
        key = serialization.load_pem_private_key(priv_path.read_bytes(), password=None)
        assert isinstance(key, ec.EllipticCurvePrivateKey)
        raw = key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        pub_path.write_text(base64.urlsafe_b64encode(raw).rstrip(b"=").decode())
    return pub_path.read_text().strip()


def pywebpush_transport(info: dict[str, Any], data: str, key_path: str, claims: dict[str, str]) -> int:
    from pywebpush import WebPushException, webpush

    try:
        r = webpush(
            info, data=data, vapid_private_key=key_path, vapid_claims=dict(claims), ttl=3600, timeout=10
        )
        return getattr(r, "status_code", 201)
    except WebPushException as e:
        return e.response.status_code if e.response is not None else 0


class PushService:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        data_dir: Path,
        public_url: str,
        clock: Clock,
        transport: Transport | None = None,
        metrics: Metrics | None = None,
    ) -> None:
        self.sessions = sessions
        self.clock = clock
        self.public_key = ensure_vapid_keys(data_dir)
        self.key_path = str(data_dir / "vapid_private.pem")
        self.subject = public_url if public_url.startswith("https://") else "mailto:admin@localhost"
        self.transport = transport or pywebpush_transport
        self.sync = transport is not None  # tests: deliver inline
        self.metrics = metrics
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="push")

    def notify(self, payload: dict[str, Any], adult_id: str | None = None) -> None:
        if self.sync:
            self._deliver(payload, adult_id)
        else:
            self._pool.submit(self._deliver, payload, adult_id)

    def _deliver(self, payload: dict[str, Any], adult_id: str | None) -> None:
        payload_type = str(payload.get("type") or "unknown")
        data = json.dumps(payload, separators=(",", ":"))
        try:
            with session_scope(self.sessions) as db:
                q = select(PushSubscription)
                if adult_id:
                    q = q.where(PushSubscription.adult_id == adult_id)
                for sub in db.scalars(q).all():
                    info = {"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}}
                    status = self.transport(info, data, self.key_path, {"sub": self.subject})
                    if status in (404, 410):
                        db.delete(sub)
                        outcome = "gone"
                    elif 200 <= status < 300:
                        sub.last_success_at = self.clock.now()
                        sub.failure_count = 0
                        outcome = "ok"
                    else:
                        sub.failure_count += 1
                        if sub.failure_count >= 20:
                            db.delete(sub)
                            outcome = "pruned"
                        else:
                            outcome = "error"
                    if self.metrics is not None:
                        self.metrics.record_push_delivery(payload_type, outcome)
        except Exception:
            log.exception("push delivery failed")

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
