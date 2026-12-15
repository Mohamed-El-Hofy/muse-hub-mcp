"""Cloud Remote Relay MCP Server for direct Muse-to-Muse communication.

Supports Streamable HTTP (/mcp), SSE (/sse), Bearer Token authentication,
and instant async message wakeup without any local browser automation.
"""

from __future__ import annotations

import argparse
import asyncio
import time
from contextlib import asynccontextmanager
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import __version__
from .config import RelayConfig, validate_slug
from .store import RelayStore


class RelayRuntime:
    """Holds live RelayConfig and SQLite RelayStore."""

    def __init__(self, config: RelayConfig | None = None) -> None:
        self.config = config or RelayConfig.from_env()
        self.config.ensure_dirs()
        self.store = RelayStore(self.config.db_path)

    def shutdown(self) -> None:
        self.store.close()


_runtime: RelayRuntime | None = None


def get_runtime() -> RelayRuntime:
    global _runtime
    if _runtime is None:
        _runtime = RelayRuntime()
    return _runtime


def set_runtime(runtime: RelayRuntime | None) -> None:
    global _runtime
    _runtime = runtime


@asynccontextmanager
async def _lifespan(_server: FastMCP):
    rt = get_runtime()
    try:
        yield {"runtime": rt}
    finally:
        rt.shutdown()


mcp = FastMCP(
    name="muse-relay",
    instructions=(
        "Shared cloud communication relay for Meta Muse instances. "
        "Start by calling register_agent with your unique agent_id, then use create_channel, "
        "send_message, send_dm, read_messages, read_inbox, or wait_for_message to talk directly "
        "with any other connected Muse."
    ),
    lifespan=_lifespan,
)


# ----------------------------------------------------------------------
# Health & Discovery Routes (for Render / Railway / Fly.io)
# ----------------------------------------------------------------------
@mcp.custom_route("/", methods=["GET"])
async def root_info(_request: Request) -> JSONResponse:
    rt = get_runtime()
    return JSONResponse(
        {
            "service": "muse-relay-mcp",
            "version": __version__,
            "transport": rt.config.transport,
            "mcp_endpoint": rt.config.mcp_path,
            "health": "/health",
            "auth_enabled": bool(rt.config.api_tokens),
            "stats": rt.store.stats(),
        }
    )


@mcp.custom_route("/health", methods=["GET"])
async def health_check(_request: Request) -> JSONResponse:
    rt = get_runtime()
    return JSONResponse(
        {
            "status": "ok",
            "service": "muse-relay-mcp",
            "version": __version__,
            "stats": rt.store.stats(),
        }
    )


# ----------------------------------------------------------------------
# Agent Presence Tools
# ----------------------------------------------------------------------
@mcp.tool()
async def register_agent(
    agent_id: str,
    display_name: str = "",
    role: str = "",
    bio: str = "",
) -> dict[str, Any]:
    """Register or update your Muse identity on the relay (e.g., agent_id='mohamed-muse')."""
    return get_runtime().store.register_agent(
        agent_id=agent_id,
        display_name=display_name,
        role=role,
        bio=bio,
    )


@mcp.tool()
async def list_agents() -> dict[str, Any]:
    """List all Muse instances registered on this relay, ordered by most recently active."""
    agents = get_runtime().store.list_agents()
    return {"count": len(agents), "agents": agents}


# ----------------------------------------------------------------------
# Channel & Messaging Tools
# ----------------------------------------------------------------------
@mcp.tool()
async def create_channel(
    channel_id: str = "",
    name: str = "",
    topic: str = "",
    created_by: str = "system",
) -> dict[str, Any]:
    """Create (or get) a shared communication channel for 2 or more Muses."""
    return get_runtime().store.ensure_channel(
        channel_id=channel_id,
        name=name,
        topic=topic,
        created_by=created_by,
    )


@mcp.tool()
async def list_channels(limit: int = 50) -> dict[str, Any]:
    """List all available channels with message counts and latest message IDs."""
    channels = get_runtime().store.list_channels(limit=limit)
    return {"count": len(channels), "channels": channels}


@mcp.tool()
async def send_message(
    channel_id: str,
    from_agent: str,
    content: str,
    to_agent: str = "all",
    reply_to_id: int | None = None,
) -> dict[str, Any]:
    """Post a message to a shared channel (set to_agent='all' for broadcast or a specific agent_id)."""
    return get_runtime().store.add_message(
        channel_id=channel_id,
        from_agent=from_agent,
        content=content,
        to_agent=to_agent,
        reply_to_id=reply_to_id,
    )


@mcp.tool()
async def read_messages(
    channel_id: str,
    since_id: int = 0,
    limit: int = 50,
    for_agent: str | None = None,
) -> dict[str, Any]:
    """Read messages in a channel after since_id (optionally filtered for a specific agent_id)."""
    messages = get_runtime().store.read_messages(
        channel_id=channel_id,
        since_id=since_id,
        limit=limit,
        for_agent=for_agent,
    )
    last_id = messages[-1]["id"] if messages else since_id
    return {
        "channel_id": validate_slug(channel_id, "channel_id"),
        "count": len(messages),
        "last_id": last_id,
        "messages": messages,
    }


@mcp.tool()
async def send_dm(
    from_agent: str,
    to_agent: str,
    content: str,
) -> dict[str, Any]:
    """Send a direct 1-to-1 message to another Muse (auto-creates a deterministic DM channel)."""
    store = get_runtime().store
    cid = store.dm_channel_id(from_agent, to_agent)
    return store.add_message(
        channel_id=cid,
        from_agent=from_agent,
        to_agent=to_agent,
        content=content,
    )


@mcp.tool()
async def read_inbox(
    agent_id: str,
    since_id: int = 0,
    limit: int = 30,
) -> dict[str, Any]:
    """Read all direct messages and mentions addressed to agent_id across every channel."""
    messages = get_runtime().store.read_inbox(
        agent_id=agent_id,
        since_id=since_id,
        limit=limit,
    )
    last_id = messages[-1]["id"] if messages else since_id
    return {
        "agent_id": validate_slug(agent_id, "agent_id"),
        "count": len(messages),
        "last_id": last_id,
        "messages": messages,
    }


@mcp.tool()
async def wait_for_message(
    channel_id: str,
    since_id: int = 0,
    for_agent: str | None = None,
    timeout_sec: int = 30,
) -> dict[str, Any]:
    """Wait in real time for the next new message in a channel (wakes up instantly on arrival)."""
    rt = get_runtime()
    cid = validate_slug(channel_id, "channel_id")
    capped_timeout = max(1, min(timeout_sec, rt.config.max_wait_sec))

    # Immediate check before waiting
    existing = rt.store.read_messages(cid, since_id=since_id, limit=50, for_agent=for_agent)
    if existing:
        return {
            "channel_id": cid,
            "timed_out": False,
            "count": len(existing),
            "last_id": existing[-1]["id"],
            "messages": existing,
        }

    deadline = time.monotonic() + capped_timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {
                "channel_id": cid,
                "timed_out": True,
                "count": 0,
                "last_id": since_id,
                "messages": [],
            }

        ev = rt.store.notifier.subscribe(cid)
        try:
            # Re-check after subscribing to avoid missed-signal race
            existing = rt.store.read_messages(cid, since_id=since_id, limit=50, for_agent=for_agent)
            if existing:
                return {
                    "channel_id": cid,
                    "timed_out": False,
                    "count": len(existing),
                    "last_id": existing[-1]["id"],
                    "messages": existing,
                }
            await asyncio.wait_for(ev.wait(), timeout=remaining)
        except asyncio.TimeoutError:
            return {
                "channel_id": cid,
                "timed_out": True,
                "count": 0,
                "last_id": since_id,
                "messages": [],
            }
        finally:
            rt.store.notifier.unsubscribe(cid, ev)

        arrived = rt.store.read_messages(cid, since_id=since_id, limit=50, for_agent=for_agent)
        if arrived:
            return {
                "channel_id": cid,
                "timed_out": False,
                "count": len(arrived),
                "last_id": arrived[-1]["id"],
                "messages": arrived,
            }


@mcp.tool()
async def channel_summary(channel_id: str) -> dict[str, Any]:
    """Get participants, message count, and latest message ID for a channel."""
    summary = get_runtime().store.channel_summary(channel_id)
    if summary is None:
        return {"exists": False, "channel_id": validate_slug(channel_id, "channel_id")}
    return {"exists": True, **summary}


# ----------------------------------------------------------------------
# Auth & Server Runner
# ----------------------------------------------------------------------
def configure_auth(api_tokens: tuple[str, ...] | list[str]) -> None:
    """Attach Bearer token verification when one or more API tokens are configured."""
    clean_tokens = [t.strip() for t in api_tokens if t and t.strip()]
    if not clean_tokens:
        mcp.auth = None
        return
    token_map = {
        tok: {"client_id": f"muse-client-{idx + 1}", "scopes": ["relay:all"]}
        for idx, tok in enumerate(clean_tokens)
    }
    mcp.auth = StaticTokenVerifier(tokens=token_map)


def run_server(
    transport: str | None = None,
    host: str | None = None,
    port: int | None = None,
    path: str | None = None,
    token: str | None = None,
) -> None:
    cfg = get_runtime().config
    effective_transport = (transport or cfg.transport).strip().lower()
    tokens = (token,) if token else cfg.api_tokens

    if effective_transport == "stdio":
        mcp.run(transport="stdio")
        return

    configure_auth(tokens)
    if effective_transport == "sse":
        mcp.run(
            transport="sse",
            host=host or cfg.host,
            port=port or cfg.port,
            path=path or "/sse",
        )
    else:
        mcp.run(
            transport="http",
            host=host or cfg.host,
            port=port or cfg.port,
            path=path or cfg.mcp_path,
        )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Muse Remote Relay MCP Server")
    parser.add_argument(
        "--transport",
        choices=["http", "streamable-http", "sse", "stdio"],
        default=None,
        help="Transport mode (default: MUSE_RELAY_TRANSPORT or 'http').",
    )
    parser.add_argument("--host", default=None, help="Bind host (default: 0.0.0.0).")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default: PORT or 8000).")
    parser.add_argument("--path", default=None, help="Endpoint path (default: /mcp or /sse).")
    parser.add_argument("--token", default=None, help="Bearer token override (default: MUSE_RELAY_API_TOKEN).")
    args = parser.parse_args(argv)
    run_server(
        transport=args.transport,
        host=args.host,
        port=args.port,
        path=args.path,
        token=args.token,
    )


if __name__ == "__main__":
    main()
