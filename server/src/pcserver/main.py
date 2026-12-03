"""`pc-server`: migrations, seed, then serve on PORT."""

from __future__ import annotations

import logging

import uvicorn
from fastapi import FastAPI

from .app import create_app
from .config import Config, load_env_files


def factory() -> FastAPI:
    load_env_files()
    cfg = Config.from_env()
    logging.basicConfig(level=cfg.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return create_app(cfg)


def main() -> None:
    load_env_files()
    cfg = Config.from_env()
    uvicorn.run(
        "pcserver.main:factory",
        factory=True,
        host="0.0.0.0",
        port=cfg.port,
        proxy_headers=True,
        forwarded_allow_ips="*",
        log_level=cfg.log_level,
        timeout_graceful_shutdown=3,
        # Longer than the idle timeout of reverse proxy upstream pools (Caddy 120 s, Traefik 90 s).
        # With the 5 s default, a proxy can reuse a connection that uvicorn just closed: random 502s.
        timeout_keep_alive=130,
    )


if __name__ == "__main__":
    main()
