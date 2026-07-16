"""Long-term memory: durable facts about users, persisted in SQLite.

One row per fact, keyed by Discord user ID. Survives restarts and persona
swaps (facts belong to the bot's life in the server, not to a character).
The DB file is plain SQLite — browseable with any viewer for auditing.
"""

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS user_facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    user_name TEXT NOT NULL,
    fact TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_user_facts_user ON user_facts(user_id);
"""


class FactStore:
    def __init__(self, path: Path | str, max_per_user: int = 15):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path)
        self._conn.executescript(SCHEMA)
        self._max_per_user = max_per_user

    def add(self, user_id: int, user_name: str, fact: str) -> bool:
        """Store a fact. Returns False for blanks and exact duplicates.

        Keeps at most max_per_user facts per user (oldest evicted first).
        """
        fact = fact.strip()
        if not fact:
            return False
        dup = self._conn.execute(
            "SELECT 1 FROM user_facts WHERE user_id = ? AND fact = ?",
            (user_id, fact),
        ).fetchone()
        if dup:
            return False
        self._conn.execute(
            "INSERT INTO user_facts (user_id, user_name, fact) VALUES (?, ?, ?)",
            (user_id, user_name, fact),
        )
        self._conn.execute(
            """DELETE FROM user_facts WHERE user_id = ? AND id NOT IN (
                   SELECT id FROM user_facts WHERE user_id = ?
                   ORDER BY id DESC LIMIT ?)""",
            (user_id, user_id, self._max_per_user),
        )
        self._conn.commit()
        return True

    def facts_for(self, user_ids: list[int]) -> list[tuple[str, str]]:
        """(user_name, fact) rows for the given users, oldest first."""
        if not user_ids:
            return []
        marks = ",".join("?" * len(user_ids))
        cur = self._conn.execute(
            f"SELECT user_name, fact FROM user_facts "
            f"WHERE user_id IN ({marks}) ORDER BY id",
            list(user_ids),
        )
        return cur.fetchall()

    def list_for(self, user_id: int) -> list[tuple[int, str, str]]:
        """(fact_id, fact, created_at) for one user, oldest first."""
        cur = self._conn.execute(
            "SELECT id, fact, created_at FROM user_facts "
            "WHERE user_id = ? ORDER BY id",
            (user_id,),
        )
        return cur.fetchall()

    def forget_user(self, user_id: int) -> int:
        cur = self._conn.execute(
            "DELETE FROM user_facts WHERE user_id = ?", (user_id,)
        )
        self._conn.commit()
        return cur.rowcount

    def forget_fact(self, fact_id: int) -> bool:
        cur = self._conn.execute(
            "DELETE FROM user_facts WHERE id = ?", (fact_id,)
        )
        self._conn.commit()
        return cur.rowcount > 0

    def stats(self) -> tuple[int, int]:
        """(total facts, distinct users)."""
        return self._conn.execute(
            "SELECT COUNT(*), COUNT(DISTINCT user_id) FROM user_facts"
        ).fetchone()

    def close(self) -> None:
        self._conn.close()
