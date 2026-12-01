"""SQLite store for raw Garmin API payloads.

Every response is kept verbatim (one row per endpoint + key, usually a calendar date or
activity id) so analysis can be re-run or changed later without re-downloading anything.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw (
    endpoint   TEXT NOT NULL,
    key        TEXT NOT NULL,
    payload    TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (endpoint, key)
);
CREATE TABLE IF NOT EXISTS state (
    name  TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS checkins (
    day        TEXT PRIMARY KEY,   -- YYYY-MM-DD the check-in describes (morning of)
    rpe        INTEGER,            -- yesterday's hardest session, 1-10 (session RPE)
    legs       INTEGER,            -- 1 fresh .. 5 very sore
    energy     INTEGER,            -- 1 drained .. 5 great
    stress     INTEGER,            -- 1 calm .. 5 very stressed
    sick       TEXT,               -- none | above | below  (the 'neck check')
    note       TEXT,
    logged_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    day     TEXT PRIMARY KEY,      -- report date
    payload TEXT NOT NULL          -- key numbers, for "what changed since yesterday"
);
"""


class Store:
    def __init__(self, path=DB_PATH) -> None:
        self.conn = sqlite3.connect(path)
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def put(self, endpoint: str, key: str, payload: Any) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO raw VALUES (?, ?, ?, ?)",
            (endpoint, str(key), json.dumps(payload), datetime.now(UTC).isoformat()),
        )

    def has(self, endpoint: str, key: str) -> bool:
        cur = self.conn.execute(
            "SELECT 1 FROM raw WHERE endpoint = ? AND key = ?", (endpoint, str(key))
        )
        return cur.fetchone() is not None

    def get(self, endpoint: str, key: str) -> Any:
        cur = self.conn.execute(
            "SELECT payload FROM raw WHERE endpoint = ? AND key = ?", (endpoint, str(key))
        )
        row = cur.fetchone()
        return json.loads(row[0]) if row else None

    def all(self, endpoint: str) -> Iterator[tuple[str, Any]]:
        cur = self.conn.execute(
            "SELECT key, payload FROM raw WHERE endpoint = ? ORDER BY key", (endpoint,)
        )
        for key, payload in cur:
            yield key, json.loads(payload)

    def keys(self, endpoint: str) -> set[str]:
        cur = self.conn.execute("SELECT key FROM raw WHERE endpoint = ?", (endpoint,))
        return {r[0] for r in cur}

    def counts(self) -> dict[str, int]:
        cur = self.conn.execute("SELECT endpoint, COUNT(*) FROM raw GROUP BY endpoint ORDER BY 1")
        return dict(cur.fetchall())

    def set_state(self, name: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (name, value))

    def get_state(self, name: str) -> str | None:
        row = self.conn.execute("SELECT value FROM state WHERE name = ?", (name,)).fetchone()
        return row[0] if row else None

    def commit(self) -> None:
        self.conn.commit()
