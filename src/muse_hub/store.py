"""SQLite storage and real-time async notification bus for Muse-to-Muse relay channels."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import validate_slug


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS agents (
    agent_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    bio TEXT NOT NULL DEFAULT '',
    last_seen TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS channels (
    channel_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id TEXT NOT NULL,
    from_agent TEXT NOT NULL,
    to_agent TEXT NOT NULL DEFAULT 'all',
    content TEXT NOT NULL,
    reply_to_id INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (channel_id) REFERENCES channels(channel_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_messages_channel ON messages(channel_id, id);
CREATE INDEX IF NOT EXISTS idx_messages_to_agent ON messages(to_agent, id);
"""


class ChannelNotifier:
    """In-memory asyncio event bus that wakes up waiting Muse clients the instant a message arrives."""

    def __init__(self) -> None:
        self._waiters: dict[str, set[asyncio.Event]] = {}

    def subscribe(self, channel_id: str) -> asyncio.Event:
        ev = asyncio.Event()
        self._waiters.setdefault(channel_id, set()).add(ev)
        return ev

    def unsubscribe(self, channel_id: str, ev: asyncio.Event) -> None:
        waiters = self._waiters.get(channel_id)
        if waiters:
            waiters.discard(ev)
            if not waiters:
                self._waiters.pop(channel_id, None)

    def notify(self, channel_id: str) -> None:
        for ev in list(self._waiters.get(channel_id, ())):
            ev.set()


class RelayStore:
    """Thread-safe SQLite store for agents, channels, direct messages, and room history."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self.notifier = ChannelNotifier()
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------
    # Agents
    # ------------------------------------------------------------------
    def register_agent(
        self,
        agent_id: str,
        display_name: str = "",
        role: str = "",
        bio: str = "",
    ) -> dict[str, Any]:
        aid = validate_slug(agent_id, "agent_id")
        now = _utc_now()
        name = (display_name or aid).strip()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM agents WHERE agent_id = ?", (aid,)
            ).fetchone()
            if existing:
                self._conn.execute(
                    """
                    UPDATE agents
                    SET display_name = ?, role = ?, bio = ?, last_seen = ?
                    WHERE agent_id = ?
                    """,
                    (
                        name if display_name else existing["display_name"],
                        role if role != "" else existing["role"],
                        bio if bio != "" else existing["bio"],
                        now,
                        aid,
                    ),
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO agents (agent_id, display_name, role, bio, last_seen, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (aid, name, role, bio, now, now),
                )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM agents WHERE agent_id = ?", (aid,)
            ).fetchone()
            return dict(row)

    def touch_agent(self, agent_id: str) -> None:
        aid = validate_slug(agent_id, "agent_id")
        now = _utc_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT agent_id FROM agents WHERE agent_id = ?", (aid,)
            ).fetchone()
            if existing:
                self._conn.execute(
                    "UPDATE agents SET last_seen = ? WHERE agent_id = ?", (now, aid)
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO agents (agent_id, display_name, role, bio, last_seen, created_at)
                    VALUES (?, ?, '', '', ?, ?)
                    """,
                    (aid, aid, now, now),
                )
            self._conn.commit()

    def list_agents(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agents ORDER BY last_seen DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Channels
    # ------------------------------------------------------------------
    def ensure_channel(
        self,
        channel_id: str = "",
        name: str = "",
        topic: str = "",
        created_by: str = "system",
    ) -> dict[str, Any]:
        cid = validate_slug(channel_id, "channel_id") if channel_id.strip() else f"ch-{uuid.uuid4().hex[:8]}"
        now = _utc_now()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM channels WHERE channel_id = ?", (cid,)
            ).fetchone()
            if not row:
                self._conn.execute(
                    """
                    INSERT INTO channels (channel_id, name, topic, created_by, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (cid, (name or cid).strip(), topic.strip(), created_by.strip() or "system", now),
                )
                self._conn.commit()
                row = self._conn.execute(
                    "SELECT * FROM channels WHERE channel_id = ?", (cid,)
                ).fetchone()
            return dict(row)

    def list_channels(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT c.*, COUNT(m.id) AS message_count, COALESCE(MAX(m.id), 0) AS last_message_id
                FROM channels c
                LEFT JOIN messages m ON m.channel_id = c.channel_id
                GROUP BY c.channel_id
                ORDER BY last_message_id DESC, c.created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def channel_summary(self, channel_id: str) -> dict[str, Any] | None:
        cid = validate_slug(channel_id, "channel_id")
        with self._lock:
            ch = self._conn.execute(
                "SELECT * FROM channels WHERE channel_id = ?", (cid,)
            ).fetchone()
            if not ch:
                return None
            stats = self._conn.execute(
                """
                SELECT COUNT(*) AS message_count, COALESCE(MAX(id), 0) AS last_message_id
                FROM messages WHERE channel_id = ?
                """,
                (cid,),
            ).fetchone()
            participants = self._conn.execute(
                "SELECT DISTINCT from_agent FROM messages WHERE channel_id = ? ORDER BY from_agent ASC",
                (cid,),
            ).fetchall()
            data = dict(ch)
            data["message_count"] = stats["message_count"]
            data["last_message_id"] = stats["last_message_id"]
            data["participants"] = [r["from_agent"] for r in participants]
            return data

    # ------------------------------------------------------------------
    # Messages & DMs
    # ------------------------------------------------------------------
    @staticmethod
    def dm_channel_id(agent_a: str, agent_b: str) -> str:
        a = validate_slug(agent_a, "from_agent")
        b = validate_slug(agent_b, "to_agent")
        first, second = sorted((a, b))
        return f"dm:{first}:{second}"

    def add_message(
        self,
        channel_id: str,
        from_agent: str,
        content: str,
        to_agent: str = "all",
        reply_to_id: int | None = None,
    ) -> dict[str, Any]:
        cid = validate_slug(channel_id, "channel_id")
        sender = validate_slug(from_agent, "from_agent")
        recipient = "all" if to_agent.strip().lower() in {"", "all", "*"} else validate_slug(to_agent, "to_agent")
        text = content.strip()
        if not text:
            raise ValueError("Message content cannot be empty.")

        self.touch_agent(sender)
        self.ensure_channel(cid, created_by=sender)
        now = _utc_now()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO messages (channel_id, from_agent, to_agent, content, reply_to_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (cid, sender, recipient, text, reply_to_id, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM messages WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            msg = dict(row)

        self.notifier.notify(cid)
        return msg

    def read_messages(
        self,
        channel_id: str,
        since_id: int = 0,
        limit: int = 50,
        for_agent: str | None = None,
    ) -> list[dict[str, Any]]:
        cid = validate_slug(channel_id, "channel_id")
        with self._lock:
            if for_agent and for_agent.strip():
                target = validate_slug(for_agent, "for_agent")
                rows = self._conn.execute(
                    """
                    SELECT * FROM messages
                    WHERE channel_id = ? AND id > ? AND (to_agent = 'all' OR to_agent = ?)
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (cid, since_id, target, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM messages
                    WHERE channel_id = ? AND id > ?
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (cid, since_id, limit),
                ).fetchall()
            return [dict(r) for r in rows]

    def read_inbox(
        self,
        agent_id: str,
        since_id: int = 0,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """Read messages directly addressed to agent_id (or in its DM channels) across all channels."""
        aid = validate_slug(agent_id, "agent_id")
        self.touch_agent(aid)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM messages
                WHERE id > ?
                  AND from_agent != ?
                  AND (to_agent = ? OR channel_id LIKE ? OR channel_id LIKE ?)
                ORDER BY id ASC
                LIMIT ?
                """,
                (since_id, aid, aid, f"dm:{aid}:%", f"dm:%:{aid}", limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def stats(self) -> dict[str, int]:
        with self._lock:
            agents = self._conn.execute("SELECT COUNT(*) FROM agents").fetchone()[0]
            channels = self._conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0]
            messages = self._conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            return {"agents": agents, "channels": channels, "messages": messages}
