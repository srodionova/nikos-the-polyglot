"""Serialized access to a shared read-only SQLite connection."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import Lock


class ReadOnlySQLite:
    def __init__(self, path: Path):
        if not path.exists():
            raise FileNotFoundError(path)
        self._connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False)
        self._lock = Lock()

    @contextmanager
    def rows(self, sql: str, parameters: tuple = ()):
        # Serialize statement execution and fetches, including use of SQLite's statement cache.
        with self._lock:
            cursor = self._connection.execute(sql, parameters)
            try:
                yield cursor
            finally:
                cursor.close()

    def fetch_all(self, sql: str, parameters: tuple = ()) -> list[tuple]:
        with self.rows(sql, parameters) as cursor:
            return cursor.fetchall()
