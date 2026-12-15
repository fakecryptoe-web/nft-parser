"""База находок (SQLite).

Продавец проходит путь: новый -> попал в открытую пачку -> просмотрен.
Пачка фиксируется в момент показа, поэтому новые находки не меняют то,
что уже на экране, а «Просмотрел» закрывает ровно показанных людей.
"""

import json
import logging
import sqlite3
import time
from pathlib import Path
from typing import Iterable, List, Optional, Set

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    closed_at REAL
);
CREATE TABLE IF NOT EXISTS sellers (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id   TEXT,
    key       TEXT NOT NULL UNIQUE,
    username  TEXT NOT NULL,
    url       TEXT NOT NULL DEFAULT '',
    gift      TEXT NOT NULL DEFAULT '',
    level     INTEGER NOT NULL DEFAULT 0,
    found_at  REAL NOT NULL,
    viewed    INTEGER NOT NULL DEFAULT 0,
    starred   INTEGER NOT NULL DEFAULT 0,
    batch_id  INTEGER REFERENCES batches(id)
);
CREATE INDEX IF NOT EXISTS idx_sellers_viewed ON sellers(viewed);
CREATE INDEX IF NOT EXISTS idx_sellers_batch ON sellers(batch_id);
-- Кого больше не проверять и не показывать.
CREATE TABLE IF NOT EXISTS known_ids (user_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS known_names (key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _read_json(path: Path):
    """None, если файла нет. Битый файл — ошибка: молча потерять историю нельзя."""
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


class Storage:
    def __init__(self, path) -> None:
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # --- настройки ---

    def get_meta(self, key: str, default: str = "") -> str:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def _set_meta(self, key: str, value: object) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, str(value)))

    def set_meta(self, key: str, value: object) -> None:
        with self.db:
            self._set_meta(key, value)

    # --- кого уже знаем ---

    def known_ids(self) -> Set[str]:
        return {r[0] for r in self.db.execute("SELECT user_id FROM known_ids")}

    def known_names(self) -> Set[str]:
        return {r[0] for r in self.db.execute("SELECT key FROM known_names")}

    def _add_ids(self, ids: Iterable[object]) -> None:
        self.db.executemany("INSERT OR IGNORE INTO known_ids VALUES (?)", [(str(i),) for i in ids])

    def _add_names(self, keys: Iterable[str]) -> None:
        self.db.executemany(
            "INSERT OR IGNORE INTO known_names VALUES (?)", [(str(k).lower(),) for k in keys]
        )

    def add_known_name(self, key: str) -> None:
        with self.db:
            self._add_names([key])

    def import_legacy(self, folder: Path) -> None:
        """Один раз переносит историю из JSON-файлов прошлой версии."""
        if self.get_meta("legacy_imported"):
            return
        ids = _read_json(folder / "reported_sellers.json") or []
        names = _read_json(folder / "reported_usernames.json") or []
        rejected = _read_json(folder / "rejected_usernames.json") or []
        pending = _read_json(folder / "pending_results.json") or {}
        with self.db:
            self._add_ids(ids)
            self._add_names(names)
            self._add_names(rejected)
            # Найдены прошлой версией, но так и не показаны: пусть будут новыми.
            for username, url, gift, level in pending.values():
                self._insert_seller(None, username, url, gift, int(level))
            self._set_meta("legacy_imported", int(time.time()))
        logger.info(
            "Перенесено из старых файлов: %s ID, %s username, %s отсеянных, %s непоказанных",
            len(ids), len(names), len(rejected), len(pending),
        )

    # --- находки ---

    def _insert_seller(self, user_id, username: str, url: str, gift: str, level: int) -> None:
        username = username.lstrip("@")
        self.db.execute(
            "INSERT OR IGNORE INTO sellers (user_id, key, username, url, gift, level, found_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (None if user_id is None else str(user_id), username.lower(), username,
             url or "", gift, level, time.time()),
        )
        self._add_names([username])
        if user_id is not None:
            self._add_ids([user_id])

    def add_seller(self, user_id, username: str, url: str, gift: str, level: int) -> None:
        with self.db:
            self._insert_seller(user_id, username, url, gift, level)

    def _count(self, where: str, args: tuple = ()) -> int:
        return self.db.execute(f"SELECT COUNT(*) FROM sellers WHERE {where}", args).fetchone()[0]

    def count_new(self) -> int:
        return self._count("viewed = 0")

    def count_starred(self) -> int:
        return self._count("starred = 1")

    def count_found_since(self, timestamp: float) -> int:
        return self._count("found_at >= ?", (timestamp,))

    # --- пачки ---

    def current_batch(self, size: int) -> Optional[int]:
        """Открытая пачка; если её нет — собирает новую из самых свежих. None — новых нет."""
        row = self.db.execute("SELECT id FROM batches WHERE closed_at IS NULL").fetchone()
        if row:
            return row["id"]
        ids = [
            r["id"] for r in self.db.execute(
                "SELECT id FROM sellers WHERE viewed = 0 ORDER BY id DESC LIMIT ?", (size,)
            )
        ]
        if not ids:
            return None
        with self.db:
            batch_id = self.db.execute("INSERT INTO batches (closed_at) VALUES (NULL)").lastrowid
            self.db.executemany(
                "UPDATE sellers SET batch_id = ? WHERE id = ?", [(batch_id, i) for i in ids]
            )
        return batch_id

    def batch_items(self, batch_id: int) -> List[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM sellers WHERE batch_id = ? ORDER BY id DESC", (batch_id,)
        ).fetchall()

    def close_batch(self, batch_id: int) -> bool:
        """False, если пачка уже закрыта (двойное нажатие, старое сообщение)."""
        with self.db:
            changed = self.db.execute(
                "UPDATE batches SET closed_at = ? WHERE id = ? AND closed_at IS NULL",
                (time.time(), batch_id),
            ).rowcount
            if changed:
                self.db.execute("UPDATE sellers SET viewed = 1 WHERE batch_id = ?", (batch_id,))
        return bool(changed)

    def has_closed_batch(self) -> bool:
        return self.db.execute(
            "SELECT 1 FROM batches WHERE closed_at IS NOT NULL LIMIT 1"
        ).fetchone() is not None

    def reopen_last_batch(self) -> bool:
        """Возвращает последнюю просмотренную пачку; открытая сейчас уходит обратно в новые."""
        row = self.db.execute(
            "SELECT id FROM batches WHERE closed_at IS NOT NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if not row:
            return False
        with self.db:
            self.db.execute(
                "UPDATE sellers SET batch_id = NULL "
                "WHERE batch_id IN (SELECT id FROM batches WHERE closed_at IS NULL)"
            )
            self.db.execute("DELETE FROM batches WHERE closed_at IS NULL")
            self.db.execute("UPDATE batches SET closed_at = NULL WHERE id = ?", (row["id"],))
            self.db.execute("UPDATE sellers SET viewed = 0 WHERE batch_id = ?", (row["id"],))
        return True

    # --- избранное ---

    def toggle_star(self, seller_id: int) -> bool:
        """Возвращает, в избранном ли продавец теперь."""
        with self.db:
            self.db.execute("UPDATE sellers SET starred = 1 - starred WHERE id = ?", (seller_id,))
        return self._count("id = ? AND starred = 1", (seller_id,)) > 0

    def starred_page(self, page: int, size: int) -> List[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM sellers WHERE starred = 1 ORDER BY id DESC LIMIT ? OFFSET ?",
            (size, page * size),
        ).fetchall()
