"""SQLite persistence for accounts, rooms, messages, and relay runs."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import validate_account_id


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    default_chat_url TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rooms (
    room_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS relay_runs (
    run_id TEXT PRIMARY KEY,
    room_id TEXT NOT NULL,
    participants_json TEXT NOT NULL,
    topic TEXT NOT NULL,
    max_rounds INTEGER NOT NULL,
    current_round INTEGER NOT NULL DEFAULT 0,
    stop_token TEXT NOT NULL DEFAULT '[DONE]',
    status TEXT NOT NULL DEFAULT 'running',
    created_at TEXT NOT NULL,
    finished_at TEXT,
    FOREIGN KEY (room_id) REFERENCES rooms(room_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id TEXT NOT NULL,
    relay_run_id TEXT,
    round_num INTEGER NOT NULL DEFAULT 0,
    from_account TEXT NOT NULL,
    to_account TEXT NOT NULL,
    content TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ok',
    created_at TEXT NOT NULL,
    FOREIGN KEY (room_id) REFERENCES rooms(room_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_messages_room_id ON messages(room_id, id);
CREATE INDEX IF NOT EXISTS idx_messages_relay_run ON messages(relay_run_id, id);
"""


class HubStore:
    """Thread-safe SQLite storage for multi-account Muse orchestration."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------
    # Accounts
    # ------------------------------------------------------------------
    def upsert_account(
        self,
        account_id: str,
        label: str | None = None,
        role: str = "",
        notes: str = "",
        default_chat_url: str = "",
    ) -> dict[str, Any]:
        aid = validate_account_id(account_id)
        now = _utc_now()
        display_label = (label or aid).strip()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM accounts WHERE account_id = ?", (aid,)
            ).fetchone()
            if existing:
                self._conn.execute(
                    """
                    UPDATE accounts
                    SET label = ?, role = ?, notes = ?, default_chat_url = ?, updated_at = ?
                    WHERE account_id = ?
                    """,
                    (
                        display_label,
                        role if role != "" else existing["role"],
                        notes if notes != "" else existing["notes"],
                        default_chat_url if default_chat_url != "" else existing["default_chat_url"],
                        now,
                        aid,
                    ),
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO accounts
                        (account_id, label, role, notes, default_chat_url, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (aid, display_label, role, notes, default_chat_url, now, now),
                )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM accounts WHERE account_id = ?", (aid,)
            ).fetchone()
            return dict(row)

    def get_account(self, account_id: str) -> dict[str, Any] | None:
        aid = validate_account_id(account_id)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM accounts WHERE account_id = ?", (aid,)
            ).fetchone()
            return dict(row) if row else None

    def list_accounts(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM accounts ORDER BY created_at ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_account(self, account_id: str) -> bool:
        aid = validate_account_id(account_id)
        with self._lock:
            cur = self._conn.execute("DELETE FROM accounts WHERE account_id = ?", (aid,))
            self._conn.commit()
            return cur.rowcount > 0

    def update_account_chat_url(self, account_id: str, chat_url: str) -> None:
        aid = validate_account_id(account_id)
        with self._lock:
            self._conn.execute(
                "UPDATE accounts SET default_chat_url = ?, updated_at = ? WHERE account_id = ?",
                (chat_url, _utc_now(), aid),
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Rooms & Messages
    # ------------------------------------------------------------------
    def ensure_room(self, room_id: str, name: str | None = None, topic: str = "") -> dict[str, Any]:
        rid = room_id.strip() or f"room-{uuid.uuid4().hex[:8]}"
        now = _utc_now()
        with self._lock:
            row = self._conn.execute("SELECT * FROM rooms WHERE room_id = ?", (rid,)).fetchone()
            if not row:
                self._conn.execute(
                    "INSERT INTO rooms (room_id, name, topic, created_at) VALUES (?, ?, ?, ?)",
                    (rid, (name or rid).strip(), topic, now),
                )
                self._conn.commit()
                row = self._conn.execute("SELECT * FROM rooms WHERE room_id = ?", (rid,)).fetchone()
            return dict(row)

    def list_rooms(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT r.*, COUNT(m.id) AS message_count
                FROM rooms r
                LEFT JOIN messages m ON m.room_id = r.room_id
                GROUP BY r.room_id
                ORDER BY r.created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def add_message(
        self,
        room_id: str,
        from_account: str,
        to_account: str,
        content: str,
        status: str = "ok",
        relay_run_id: str | None = None,
        round_num: int = 0,
    ) -> dict[str, Any]:
        self.ensure_room(room_id)
        now = _utc_now()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO messages
                    (room_id, relay_run_id, round_num, from_account, to_account, content, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (room_id, relay_run_id, round_num, from_account, to_account, content, status, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM messages WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return dict(row)

    def get_room_messages(
        self,
        room_id: str,
        limit: int = 50,
        since_id: int = 0,
    ) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM messages
                WHERE room_id = ? AND id > ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (room_id, since_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Relay Runs
    # ------------------------------------------------------------------
    def create_relay_run(
        self,
        room_id: str,
        participants: list[str],
        topic: str,
        max_rounds: int,
        stop_token: str = "[DONE]",
    ) -> dict[str, Any]:
        self.ensure_room(room_id, name=room_id, topic=topic)
        run_id = f"relay-{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO relay_runs
                    (run_id, room_id, participants_json, topic, max_rounds, current_round, stop_token, status, created_at)
                VALUES (?, ?, ?, ?, ?, 0, ?, 'running', ?)
                """,
                (run_id, room_id, json.dumps(participants), topic, max_rounds, stop_token, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM relay_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            return dict(row)

    def update_relay_run(
        self,
        run_id: str,
        current_round: int,
        status: str,
        finished: bool = False,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE relay_runs
                SET current_round = ?, status = ?, finished_at = CASE WHEN ? THEN ? ELSE finished_at END
                WHERE run_id = ?
                """,
                (current_round, status, 1 if finished else 0, _utc_now(), run_id),
            )
            self._conn.commit()

    def get_relay_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM relay_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if not row:
                return None
            data = dict(row)
            data["participants"] = json.loads(data.pop("participants_json"))
            return data
