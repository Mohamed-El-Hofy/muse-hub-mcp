"""Environment-driven configuration for Muse Hub MCP."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

ACCOUNT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int, minimum: int = 1) -> int:
    if value is None:
        return default
    try:
        return max(minimum, int(value.strip()))
    except ValueError:
        return default


def validate_account_id(account_id: str) -> str:
    """Validate and normalize an account identifier safe for directory names."""
    cleaned = account_id.strip().lower()
    if not ACCOUNT_ID_RE.match(cleaned):
        raise ValueError(
            "Invalid account_id. Use 1-32 lowercase letters, digits, '-' or '_', starting with a letter or digit."
        )
    return cleaned


@dataclass(frozen=True)
class HubConfig:
    """Runtime settings for Muse Hub MCP."""

    base_url: str
    profiles_dir: Path
    data_dir: Path
    db_path: Path
    browser_channel: str | None
    headless: bool
    max_open_browsers: int
    default_timeout_sec: int
    api_token: str | None = None
    http_host: str = "127.0.0.1"
    http_port: int = 8765
    poll_interval_sec: float = 1.5
    stable_polls_required: int = 3

    @classmethod
    def from_env(cls, root_dir: Path | None = None) -> "HubConfig":
        root = (root_dir or Path(os.getenv("MUSE_HUB_HOME", Path.cwd()))).resolve()
        profiles_dir = Path(os.getenv("MUSE_HUB_PROFILES_DIR", root / "profiles")).resolve()
        data_dir = Path(os.getenv("MUSE_HUB_DATA_DIR", root / "data")).resolve()
        channel_raw = os.getenv("MUSE_HUB_BROWSER_CHANNEL", "auto").strip().lower()
        if channel_raw in {"", "chromium", "bundled"}:
            channel: str | None = None
        else:
            channel = channel_raw
        token_raw = os.getenv("MUSE_HUB_API_TOKEN", "").strip()
        return cls(
            base_url=os.getenv("MUSE_HUB_URL", "https://muse.ai").rstrip("/"),
            profiles_dir=profiles_dir,
            data_dir=data_dir,
            db_path=data_dir / "hub.db",
            browser_channel=channel,
            headless=_parse_bool(os.getenv("MUSE_HUB_HEADLESS"), default=True),
            max_open_browsers=_parse_int(os.getenv("MUSE_HUB_MAX_OPEN"), default=4, minimum=1),
            default_timeout_sec=_parse_int(os.getenv("MUSE_HUB_TIMEOUT_SEC"), default=180, minimum=15),
            api_token=token_raw if token_raw else None,
            http_host=os.getenv("MUSE_HUB_HOST", "127.0.0.1").strip() or "127.0.0.1",
            http_port=_parse_int(os.getenv("MUSE_HUB_PORT"), default=8765, minimum=1),
            poll_interval_sec=float(os.getenv("MUSE_HUB_POLL_INTERVAL_SEC", "1.5")),
            stable_polls_required=_parse_int(os.getenv("MUSE_HUB_STABLE_POLLS"), default=3, minimum=1),
        )

    def ensure_dirs(self) -> None:
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
