"""Unit tests for Muse Hub MCP (config, SQLite store, relay engine, LRU pool, MCP server)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from muse_hub.browser_pool import BrowserPool, ManagedProfile
from muse_hub.config import HubConfig, validate_account_id
from muse_hub.relay import RelayEngine
from muse_hub.store import HubStore


def _make_config(tmp_path: Path, max_open: int = 2) -> HubConfig:
    cfg = HubConfig(
        base_url="https://muse.ai",
        profiles_dir=tmp_path / "profiles",
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "hub.db",
        browser_channel="chrome",
        headless=True,
        max_open_browsers=max_open,
        default_timeout_sec=30,
    )
    cfg.ensure_dirs()
    return cfg


def test_validate_account_id():
    assert validate_account_id(" Acc_1 ") == "acc_1"
    assert validate_account_id("researcher-01") == "researcher-01"
    with pytest.raises(ValueError):
        validate_account_id("../evil")
    with pytest.raises(ValueError):
        validate_account_id("")


def test_store_accounts_rooms_and_messages(tmp_path: Path):
    cfg = _make_config(tmp_path)
    store = HubStore(cfg.db_path)
    try:
        a1 = store.upsert_account("acc1", label="Alpha", role="Researcher")
        assert a1["account_id"] == "acc1"
        assert a1["role"] == "Researcher"

        # Update preserves unset fields
        a1_updated = store.upsert_account("acc1", label="Alpha Prime")
        assert a1_updated["label"] == "Alpha Prime"
        assert a1_updated["role"] == "Researcher"

        store.ensure_room("room-1", name="Strategy", topic="Launch")
        m1 = store.add_message("room-1", "acc1", "acc2", "Hello from acc1")
        m2 = store.add_message("room-1", "acc2", "acc1", "Reply from acc2")

        msgs = store.get_room_messages("room-1")
        assert [m["id"] for m in msgs] == [m1["id"], m2["id"]]
        assert store.list_rooms()[0]["message_count"] == 2
        assert store.delete_account("acc1") is True
    finally:
        store.close()


class FakeAdapter:
    """Deterministic fake MuseAdapter for testing multi-account relays and broadcasts."""

    def __init__(self, responses: dict[str, list[dict[str, Any]]]) -> None:
        self.responses = {k: list(v) for k, v in responses.items()}
        self.calls: list[tuple[str, str]] = []

    async def send_message(
        self,
        account_id: str,
        message: str,
        wait_for_reply: bool = True,
        timeout_sec: int | None = None,
        new_chat: bool = False,
        chat_url: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append((account_id, message))
        queue = self.responses.get(account_id, [])
        if queue:
            return queue.pop(0)
        return {"account_id": account_id, "status": "ok", "reply": f"Ack from {account_id}"}


async def test_relay_dialogue_early_stop(tmp_path: Path):
    cfg = _make_config(tmp_path)
    store = HubStore(cfg.db_path)
    try:
        store.upsert_account("acc1", role="Planner")
        store.upsert_account("acc2", role="Reviewer")
        adapter = FakeAdapter(
            {
                "acc1": [{"status": "ok", "reply": "Here is v1 plan."}],
                "acc2": [{"status": "ok", "reply": "Looks solid! [DONE]"}],
            }
        )
        engine = RelayEngine(cfg, store, adapter)
        res = await engine.relay_dialogue(
            participants=["acc1", "acc2"],
            topic="Plan Q3 launch",
            max_rounds=4,
            room_id="q3-room",
        )
        assert res["status"] == "completed"
        assert res["rounds_completed"] == 1
        assert "[DONE]" in res["stop_reason"]
        assert len(res["transcript"]) == 2
        assert len(store.get_room_messages("q3-room")) == 3  # orchestrator seed + 2 turns
    finally:
        store.close()


async def test_relay_dialogue_pauses_on_approval(tmp_path: Path):
    cfg = _make_config(tmp_path)
    store = HubStore(cfg.db_path)
    try:
        adapter = FakeAdapter(
            {
                "acc1": [{"status": "waiting_approval", "reply": "Approve payment?"}],
            }
        )
        engine = RelayEngine(cfg, store, adapter)
        res = await engine.relay_dialogue(
            participants=["acc1", "acc2"],
            topic="Book flight",
            max_rounds=3,
        )
        assert res["status"] == "paused_waiting_approval"
        assert len(res["transcript"]) == 1
    finally:
        store.close()


async def test_broadcast_chunks_across_many_accounts(tmp_path: Path):
    cfg = _make_config(tmp_path, max_open=2)
    store = HubStore(cfg.db_path)
    try:
        adapter = FakeAdapter({})
        engine = RelayEngine(cfg, store, adapter)
        ids = [f"acc{i}" for i in range(1, 7)]  # 6 accounts with max_open=2 -> 3 batches
        res = await engine.broadcast(account_ids=ids, message="Ping all", parallel=True)
        assert res["sent_count"] == 6
        assert len(adapter.calls) == 6
    finally:
        store.close()


async def test_browser_pool_lru_eviction(tmp_path: Path):
    cfg = _make_config(tmp_path, max_open=2)
    pool = BrowserPool(cfg)

    ctx1 = AsyncMock()
    ctx2 = AsyncMock()
    pool._profiles["acc1"] = ManagedProfile("acc1", tmp_path / "profiles" / "acc1", ctx1, True)
    pool._profiles["acc2"] = ManagedProfile("acc2", tmp_path / "profiles" / "acc2", ctx2, True)

    # Lock acc1 so LRU eviction must skip acc1 and evict idle acc2
    async with pool.get_account_lock("acc1"):
        await pool._evict_if_needed(exclude_account="acc3")

    assert "acc1" in pool._profiles
    assert "acc2" not in pool._profiles
    ctx2.close.assert_awaited_once()
    ctx1.close.assert_not_awaited()


async def test_mcp_server_registers_all_tools():
    from muse_hub.server import configure_auth, mcp

    tools = await mcp.list_tools()
    names = {t.name for t in tools}
    expected = {
        "account_add",
        "account_list",
        "account_remove",
        "account_login",
        "account_status",
        "account_close",
        "send_message",
        "read_last",
        "list_chats",
        "open_chat",
        "relay_dialogue",
        "broadcast",
        "room_post",
        "room_list",
        "room_history",
        "inspect_dom",
    }
    assert expected.issubset(names)

    configure_auth("test-secret-token")
    assert mcp.auth is not None
    mcp.auth = None


async def test_browser_pool_auto_channel_fallback(tmp_path: Path):
    cfg = HubConfig(
        base_url="https://muse.ai",
        profiles_dir=tmp_path / "profiles",
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "hub.db",
        browser_channel="auto",
        headless=True,
        max_open_browsers=2,
        default_timeout_sec=30,
    )
    pool = BrowserPool(cfg)

    fake_ctx = AsyncMock()
    fake_pw = AsyncMock()
    # First call (channel="chrome") fails; second call (bundled Chromium) succeeds
    fake_pw.chromium.launch_persistent_context.side_effect = [RuntimeError("Chrome missing"), fake_ctx]

    ctx = await pool._launch_context(fake_pw, {"user_data_dir": "x", "headless": True})
    assert ctx is fake_ctx
    assert fake_pw.chromium.launch_persistent_context.await_count == 2


def test_cli_parser_commands():
    from muse_hub.cli import build_parser

    parser = build_parser()
    args = parser.parse_args(["serve", "--transport", "http", "--port", "9000", "--token", "abc"])
    assert args.command == "serve"
    assert args.transport == "http"
    assert args.port == 9000
    assert args.token == "abc"

    args2 = parser.parse_args(["relay", "--participants", "acc1,acc2", "--topic", "Test", "--rounds", "2"])
    assert args2.command == "relay"
    assert args2.rounds == 2
