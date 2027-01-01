from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

SERVER_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = SERVER_DIR.parent


def load_env_files() -> None:
    """Dev only: read the repo-root `.env`. Real env vars win."""
    env = REPO_ROOT / ".env"
    if env.is_file() and os.environ.get("PC_NO_DOTENV") != "1":
        load_dotenv(env, override=False)


# The signed Mac app of the Guardian project (GitHub Releases). Servers proxy this feed.
OFFICIAL_APPCAST = "https://github.com/opendle/guardian/releases/latest/download/appcast.xml"


@dataclass
class Config:
    public_url: str = "http://localhost:5173"
    data_dir: Path = field(default_factory=lambda: SERVER_DIR / ".data")
    port: int = 8787
    metrics_host: str = "127.0.0.1"
    metrics_port: int = 9108
    web_dist: Path | None = None
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_reasoning_effort: str = ""
    tz: str = "UTC"
    log_level: str = "info"
    dev: bool = False
    # Mac app feed when $DATA_DIR/updates/macos/appcast.xml is missing. Empty: local releases only.
    mac_appcast_url: str = ""

    @property
    def rp_id(self) -> str:
        return urlparse(self.public_url).hostname or "localhost"

    @property
    def origin(self) -> str:
        p = urlparse(self.public_url)
        return f"{p.scheme}://{p.netloc}"

    @property
    def secure_cookies(self) -> bool:
        return self.public_url.startswith("https://")

    @property
    def db_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'app.db'}"

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and self.llm_model)

    @classmethod
    def from_env(cls) -> Config:
        e = os.environ
        web = e.get("WEB_DIST")
        return cls(
            public_url=e.get("PUBLIC_URL", "http://localhost:5173").rstrip("/"),
            data_dir=Path(e.get("DATA_DIR", str(SERVER_DIR / ".data"))).resolve(),
            port=int(e.get("PORT", "8787")),
            metrics_host=e.get("METRICS_HOST", "127.0.0.1"),
            metrics_port=int(e.get("METRICS_PORT", "9108")),
            web_dist=Path(web).resolve() if web else (REPO_ROOT / "web" / "dist"),
            llm_base_url=e.get("LLM_BASE_URL", ""),
            llm_api_key=e.get("LLM_API_KEY", ""),
            llm_model=e.get("LLM_MODEL", ""),
            llm_reasoning_effort=e.get("LLM_REASONING_EFFORT", ""),
            tz=e.get("TZ", "") or "UTC",
            log_level=e.get("LOG_LEVEL", "info").lower(),
            dev=e.get("PC_DEV") == "1",
            mac_appcast_url=e.get("MAC_APPCAST_URL", OFFICIAL_APPCAST),
        )
