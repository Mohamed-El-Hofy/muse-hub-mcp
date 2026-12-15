"""Tests for Muse Remote Relay MCP Server (store, live wakeup, auth, routes, tools)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from muse_hub.config import RelayConfig, validate_slug
from muse_hub.server import (
    RelayRuntime,
    channel_summary,
    configure_auth,
    create_channel,
    list_agents,
    list_channels,
    mcp,
    read_inbox,
    read_messages,
    register_agent,
    send_dm,
    send_message,
    set_runtime,
    wait_for_message,
)
from muse_hub.store import RelayStore


def _make_config(tmp_path: Path, tokens: tuple[str, ...] = ("secret-1",)) -> RelayConfig:
    cfg = RelayConfig(
        host="127.0.0.1",
        port=8000,
        transport="http",
        mcp_path="/mcp",
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "relay.db",
        api_tokens=tokens,
        max_wait_sec=10,
    )
    cfg.ensure_dirs()
    return cfg


def test_validate_slug():
    assert validate_slug(" Mohamed-Muse ") == "mohamed-muse"
    assert validate_slug("dm:a:b") == "dm:a:b"
    with pytest.raises(ValueError):
        validate_slug("../bad")
    with pytest.raises(ValueError):
        validate_slug("")


def test_store_agents_channels_dms_and_inbox(tmp_path: Path):
    cfg = _make_config(tmp_path)
    store = RelayStore(cfg.db_path)
    try:
        a1 = store.register_agent("muse-a", display_name="Muse A", role="Researcher")
        a2 = store.register_agent("muse-b", display_name="Muse B", role="Builder")
        assert a1["agent_id"] == "muse-a"
        assert len(store.list_agents()) == 2

        store.ensure_channel("general", name="General", topic="Sync", created_by="muse-a")
        m1 = store.add_message("general", "muse-a", "Hello everyone!")
        assert m1["to_agent"] == "all"

        dm_cid = store.dm_channel_id("muse-b", "muse-a")
        assert dm_cid == "dm:muse-a:muse-b"
        m2 = store.add_message(dm_cid, "muse-a", "Private note for B", to_agent="muse-b")

        inbox_b = store.read_inbox("muse-b")
        assert [m["id"] for m in inbox_b] == [m2["id"]]
        assert store.read_inbox("muse-a") == []

        summary = store.channel_summary("general")
        assert summary is not None
        assert summary["message_count"] == 1
        assert summary["participants"] == ["muse-a"]
    finally:
        store.close()


async def test_wait_for_message_wakes_up_immediately(tmp_path: Path):
    rt = RelayRuntime(_make_config(tmp_path))
    set_runtime(rt)
    try:
        await create_channel("live-room", name="Live Room")

        async def delayed_sender():
            await asyncio.sleep(0.08)
            await send_message("live-room", "muse-b", "Instant reply!", to_agent="muse-a")

        sender_task = asyncio.create_task(delayed_sender())
        res = await wait_for_message("live-room", since_id=0, for_agent="muse-a", timeout_sec=5)
        await sender_task

        assert res["timed_out"] is False
        assert res["count"] == 1
        assert res["messages"][0]["content"] == "Instant reply!"
    finally:
        rt.shutdown()
        set_runtime(None)


async def test_mcp_tools_and_dm_end_to_end(tmp_path: Path):
    rt = RelayRuntime(_make_config(tmp_path))
    set_runtime(rt)
    try:
        await register_agent("muse-1", display_name="Muse 1", role="Planner")
        await register_agent("muse-2", display_name="Muse 2", role="Reviewer")
        agents = await list_agents()
        assert agents["count"] == 2

        await send_dm("muse-1", "muse-2", "Ready to sync?")
        inbox = await read_inbox("muse-2")
        assert inbox["count"] == 1
        assert inbox["messages"][0]["content"] == "Ready to sync?"

        channels = await list_channels()
        assert channels["count"] == 1

        dm_cid = channels["channels"][0]["channel_id"]
        msgs = await read_messages(dm_cid)
        assert msgs["count"] == 1

        summary = await channel_summary(dm_cid)
        assert summary["exists"] is True
        assert summary["message_count"] == 1
    finally:
        rt.shutdown()
        set_runtime(None)


async def test_server_registers_all_tools_and_auth():
    tools = await mcp.list_tools()
    names = {t.name for t in tools}
    expected = {
        "register_agent",
        "list_agents",
        "create_channel",
        "list_channels",
        "send_message",
        "read_messages",
        "send_dm",
        "read_inbox",
        "wait_for_message",
        "channel_summary",
    }
    assert expected == names

    configure_auth(("tok-1", "tok-2"))
    assert mcp.auth is not None
    configure_auth(())
    assert mcp.auth is None
