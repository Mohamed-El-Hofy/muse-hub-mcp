"""FastMCP server exposing multi-account Meta Muse (muse.ai) orchestration tools."""

from __future__ import annotations

import argparse
import shutil
from contextlib import asynccontextmanager
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier

from .browser_pool import BrowserPool
from .config import HubConfig, validate_account_id
from .muse_adapter import MuseAdapter
from .relay import RelayEngine
from .store import HubStore


class HubRuntime:
    """Container holding live store, browser pool, adapter, and relay engine."""

    def __init__(self, config: HubConfig | None = None) -> None:
        self.config = config or HubConfig.from_env()
        self.config.ensure_dirs()
        self.store = HubStore(self.config.db_path)
        self.pool = BrowserPool(self.config)
        self.adapter = MuseAdapter(self.config, self.pool, self.store)
        self.relay = RelayEngine(self.config, self.store, self.adapter)

    async def shutdown(self) -> None:
        await self.pool.close_all()
        self.store.close()


_runtime: HubRuntime | None = None


def get_runtime() -> HubRuntime:
    global _runtime
    if _runtime is None:
        _runtime = HubRuntime()
    return _runtime


@asynccontextmanager
async def _lifespan(_server: FastMCP):
    rt = get_runtime()
    try:
        yield {"runtime": rt}
    finally:
        await rt.shutdown()


mcp = FastMCP(
    name="muse-hub",
    instructions=(
        "Multi-account Meta Muse (muse.ai) orchestration hub. "
        "Register isolated Chrome profiles per account, log in once per profile via account_login, "
        "then send direct messages, broadcast prompts, or run automated multi-account relay dialogues."
    ),
    lifespan=_lifespan,
)


# ----------------------------------------------------------------------
# Account Management Tools
# ----------------------------------------------------------------------
@mcp.tool()
async def account_add(
    account_id: str,
    label: str = "",
    role: str = "",
    notes: str = "",
    default_chat_url: str = "",
) -> dict[str, Any]:
    """Register or update a Muse account profile (e.g., 'researcher', 'critic', 'acc1')."""
    rt = get_runtime()
    acct = rt.store.upsert_account(
        account_id=account_id,
        label=label or account_id,
        role=role,
        notes=notes,
        default_chat_url=default_chat_url,
    )
    acct["profile_dir"] = str(rt.pool.profile_dir_for(acct["account_id"]))
    acct["is_open"] = rt.pool.is_open(acct["account_id"])
    return acct


@mcp.tool()
async def account_list() -> dict[str, Any]:
    """List all registered Muse accounts along with live browser pool status."""
    rt = get_runtime()
    accounts = rt.store.list_accounts()
    for acct in accounts:
        aid = acct["account_id"]
        acct["is_open"] = rt.pool.is_open(aid)
        acct["profile_dir"] = str(rt.pool.profile_dir_for(aid))
    return {
        "count": len(accounts),
        "max_open_browsers": rt.config.max_open_browsers,
        "open_count": len(rt.pool.open_accounts()),
        "accounts": accounts,
    }


@mcp.tool()
async def account_remove(account_id: str, delete_profile_files: bool = False) -> dict[str, Any]:
    """Remove an account from the registry and close its browser (optionally deleting its Chrome profile dir)."""
    rt = get_runtime()
    aid = validate_account_id(account_id)
    await rt.pool.close_account(aid)
    removed = rt.store.delete_account(aid)
    deleted_dir = False
    if delete_profile_files:
        pdir = rt.pool.profile_dir_for(aid)
        if pdir.exists():
            shutil.rmtree(pdir, ignore_errors=True)
            deleted_dir = True
    return {"account_id": aid, "removed": removed, "deleted_profile_files": deleted_dir}


@mcp.tool()
async def account_login(account_id: str) -> dict[str, Any]:
    """Open a visible Chrome window for an isolated account profile so you can sign in to muse.ai once."""
    return await get_runtime().adapter.open_login_window(account_id)


@mcp.tool()
async def account_status(account_id: str) -> dict[str, Any]:
    """Check whether an account is logged in and ready, working, or waiting for approval."""
    return await get_runtime().adapter.check_status(account_id)


@mcp.tool()
async def account_close(account_id: str) -> dict[str, Any]:
    """Close an account's Chrome browser to free RAM while keeping its login session saved on disk."""
    rt = get_runtime()
    closed = await rt.pool.close_account(account_id)
    return {"account_id": validate_account_id(account_id), "closed": closed}


# ----------------------------------------------------------------------
# Direct Messaging & Navigation Tools
# ----------------------------------------------------------------------
@mcp.tool()
async def send_message(
    account_id: str,
    message: str,
    wait_for_reply: bool = True,
    timeout_sec: int | None = None,
    new_chat: bool = False,
    chat_url: str | None = None,
    room_id: str | None = None,
) -> dict[str, Any]:
    """Send a message to a specific Muse account and optionally wait for its response."""
    rt = get_runtime()
    aid = validate_account_id(account_id)
    result = await rt.adapter.send_message(
        account_id=aid,
        message=message,
        wait_for_reply=wait_for_reply,
        timeout_sec=timeout_sec,
        new_chat=new_chat,
        chat_url=chat_url,
    )
    if room_id:
        rt.store.add_message(room_id=room_id, from_account="orchestrator", to_account=aid, content=message)
        if result.get("reply"):
            rt.store.add_message(
                room_id=room_id,
                from_account=aid,
                to_account="orchestrator",
                content=result["reply"],
                status=result.get("status", "ok"),
            )
    return result


@mcp.tool()
async def read_last(account_id: str) -> dict[str, Any]:
    """Read the latest assistant reply from an account's active Muse chat."""
    return await get_runtime().adapter.read_last_message(account_id)


@mcp.tool()
async def list_chats(account_id: str, limit: int = 20) -> dict[str, Any]:
    """List visible chat threads in the sidebar for an account."""
    return await get_runtime().adapter.list_chats(account_id, limit=limit)


@mcp.tool()
async def open_chat(account_id: str, chat_url: str, set_default: bool = True) -> dict[str, Any]:
    """Open a specific Muse chat URL in an account's browser profile."""
    return await get_runtime().adapter.open_chat(account_id, chat_url=chat_url, set_default=set_default)


# ----------------------------------------------------------------------
# Multi-Account Inter-Communication Tools
# ----------------------------------------------------------------------
@mcp.tool()
async def relay_dialogue(
    participants: list[str],
    topic: str,
    initial_message: str | None = None,
    max_rounds: int = 3,
    room_id: str | None = None,
    stop_token: str = "[DONE]",
    timeout_sec: int | None = None,
    new_chat: bool = False,
) -> dict[str, Any]:
    """Run an automated multi-round conversation between 2..N Muse accounts, storing the transcript in SQLite."""
    return await get_runtime().relay.relay_dialogue(
        participants=participants,
        topic=topic,
        initial_message=initial_message,
        max_rounds=max_rounds,
        room_id=room_id,
        stop_token=stop_token,
        timeout_sec=timeout_sec,
        new_chat=new_chat,
    )


@mcp.tool()
async def broadcast(
    account_ids: list[str],
    message: str,
    room_id: str | None = None,
    wait_for_reply: bool = True,
    parallel: bool = True,
    timeout_sec: int | None = None,
    new_chat: bool = False,
) -> dict[str, Any]:
    """Send the same prompt to 2..10+ Muse accounts (batched by max_open_browsers) and collect all replies."""
    return await get_runtime().relay.broadcast(
        account_ids=account_ids,
        message=message,
        room_id=room_id,
        wait_for_reply=wait_for_reply,
        parallel=parallel,
        timeout_sec=timeout_sec,
        new_chat=new_chat,
    )


@mcp.tool()
async def room_list(limit: int = 50) -> dict[str, Any]:
    """List shared conversation rooms stored in SQLite."""
    rooms = get_runtime().store.list_rooms(limit=limit)
    return {"count": len(rooms), "rooms": rooms}


@mcp.tool()
async def room_post(
    room_id: str,
    from_account: str,
    content: str,
    to_account: str = "all",
) -> dict[str, Any]:
    """Post a message directly to a shared SQLite room (ideal for remote Muse Custom Connectors)."""
    rt = get_runtime()
    return rt.store.add_message(
        room_id=room_id,
        from_account=from_account.strip(),
        to_account=to_account.strip() or "all",
        content=content,
        status="ok",
    )


@mcp.tool()
async def room_history(room_id: str, limit: int = 50, since_id: int = 0) -> dict[str, Any]:
    """Read message history for a shared room from SQLite."""
    messages = get_runtime().store.get_room_messages(room_id=room_id, limit=limit, since_id=since_id)
    return {"room_id": room_id, "count": len(messages), "messages": messages}


@mcp.tool()
async def inspect_dom(account_id: str) -> dict[str, Any]:
    """Inspect interactive DOM elements on muse.ai to diagnose selector changes."""
    return await get_runtime().adapter.inspect_dom(account_id)


def configure_auth(api_token: str | None) -> None:
    """Attach Bearer token verification when serving over HTTP."""
    if api_token:
        mcp.auth = StaticTokenVerifier(
            tokens={
                api_token: {
                    "client_id": "muse-hub-client",
                    "scopes": ["muse:all"],
                }
            }
        )


def run_server(
    transport: str = "stdio",
    host: str | None = None,
    port: int | None = None,
    path: str = "/mcp",
    token: str | None = None,
) -> None:
    cfg = get_runtime().config
    if transport in {"http", "streamable-http"}:
        effective_token = token if token is not None else cfg.api_token
        configure_auth(effective_token)
        mcp.run(
            transport="http",
            host=host or cfg.http_host,
            port=port or cfg.http_port,
            path=path,
        )
    else:
        mcp.run(transport="stdio")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Muse Hub MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "http", "streamable-http"],
        default="stdio",
        help="MCP transport mode (default: stdio; use http for remote Muse Custom Connectors).",
    )
    parser.add_argument("--host", default=None, help="Bind host for HTTP mode (default: MUSE_HUB_HOST or 127.0.0.1).")
    parser.add_argument("--port", type=int, default=None, help="Bind port for HTTP mode (default: MUSE_HUB_PORT or 8765).")
    parser.add_argument("--path", default="/mcp", help="HTTP endpoint path (default: /mcp).")
    parser.add_argument("--token", default=None, help="Bearer token for HTTP auth (overrides MUSE_HUB_API_TOKEN).")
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
