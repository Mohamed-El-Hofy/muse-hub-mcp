"""Environment-driven configuration for Muse Remote Relay MCP Server."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_.:-]{0,63}$")


def _parse_int(value: str | None, default: int, minimum: int = 1) -> int:
    if value is None:
        return default
    try:
        return max(minimum, int(value.strip()))
    except ValueError:
        return default


def validate_slug(value: str, field_name: str = "id") -> str:
    """Validate and normalize an agent_id or channel_id."""
    cleaned = value.strip().lower()
    if not SLUG_RE.match(cleaned):
        raise ValueError(
            f"Invalid {field_name}. Use 1-64 lowercase letters, digits, '.', ':', '-' or '_', "
            "starting with a letter or digit."
        )
    return cleaned


@dataclass(frozen=True)
class RelayConfig:
    """Runtime settings for the cloud Remote Relay MCP Server."""

    host: str
    port: int
    transport: str
    mcp_path: str
    data_dir: Path
    db_path: Path
    api_tokens: tuple[str, ...]
    max_wait_sec: int = 60

    @classmethod
    def from_env(cls, root_dir: Path | None = None) -> "RelayConfig":
        root = (root_dir or Path(os.getenv("MUSE_RELAY_HOME", Path.cwd()))).resolve()
        data_dir = Path(os.getenv("MUSE_RELAY_DATA_DIR", root / "data")).resolve()
        transport = os.getenv("MUSE_RELAY_TRANSPORT", "http").strip().lower()
        if transport not in {"http", "streamable-http", "sse", "stdio"}:
            transport = "http"

        default_path = "/sse" if transport == "sse" else "/mcp"
        mcp_path = os.getenv("MUSE_RELAY_PATH", default_path).strip() or default_path

        # Support standard cloud PORT env var (Render, Railway, Fly.io, Cloud Run)
        port_raw = os.getenv("PORT") or os.getenv("MUSE_RELAY_PORT")

        tokens: list[str] = []
        single = os.getenv("MUSE_RELAY_API_TOKEN", "").strip()
        if single:
            tokens.append(single)
        multi = os.getenv("MUSE_RELAY_API_TOKENS", "").strip()
        if multi:
            for item in multi.split(","):
                t = item.strip()
                if t and t not in tokens:
                    tokens.append(t)

        return cls(
            host=os.getenv("MUSE_RELAY_HOST", "0.0.0.0").strip() or "0.0.0.0",
            port=_parse_int(port_raw, default=8000, minimum=1),
            transport=transport,
            mcp_path=mcp_path,
            data_dir=data_dir,
            db_path=data_dir / "relay.db",
            api_tokens=tuple(tokens),
            max_wait_sec=_parse_int(os.getenv("MUSE_RELAY_MAX_WAIT_SEC"), default=60, minimum=5),
        )

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
