"""What the bot did: one record per gamesheet received, plus its log. The dashboard reads this.

Gamesheets name minors, so this stores only facts about the processing (sizes, counts, outcomes, which fields were
doubtful), never anything that was read off a sheet. Secrets are stripped from log lines before they are written.
"""

import json
import logging
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

MAX_LOG_LINES = 5000


class Status(StrEnum):
    RECEIVED = "received"  # downloading and preparing the image
    READING = "reading"  # waiting for Gemini
    READ = "read"
    SAVED = "saved"  # kept, but there is no Gemini key to read it with
    REFUSED = "refused"  # the file itself was not usable
    FAILED = "failed"


SCHEMA = """
CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at TEXT NOT NULL,
    finished_at TEXT,
    user_id INTEGER NOT NULL,
    file_type TEXT NOT NULL,
    size_bytes INTEGER,
    compressed INTEGER NOT NULL,
    pages INTEGER,
    width INTEGER,
    height INTEGER,
    low_resolution INTEGER,
    status TEXT NOT NULL,
    problem TEXT,
    detail TEXT,
    model TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost_usd REAL,
    players INTEGER,
    cautions INTEGER,
    send_offs INTEGER,
    doubtful TEXT,
    report TEXT
);
CREATE TABLE IF NOT EXISTS log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    level TEXT NOT NULL,
    logger TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def now() -> str:
    return datetime.now(UTC).isoformat()


class ActivityStore:
    """A small SQLite file. Each call opens its own connection, so the bot and the dashboard can share it."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(submissions)")}
            if "report" not in columns:  # databases from before the question flow
                db.execute("ALTER TABLE submissions ADD COLUMN report TEXT")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    # --- gamesheets ---

    def add_submission(self, *, user_id: int, file_type: str, size_bytes: int | None, compressed: bool) -> int:
        with self._connect() as db:
            return db.execute(
                "INSERT INTO submissions (received_at, user_id, file_type, size_bytes, compressed, status)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (now(), user_id, file_type, size_bytes, compressed, Status.RECEIVED),
            ).lastrowid

    def update(self, submission_id: int, **fields) -> None:
        """Set columns by name. Any final status also stamps `finished_at`."""
        if "doubtful" in fields:
            fields["doubtful"] = json.dumps(fields["doubtful"])
        if fields.get("status") not in (None, Status.RECEIVED, Status.READING):
            fields["finished_at"] = now()
        columns = ", ".join(f"{name} = ?" for name in fields)
        with self._connect() as db:
            db.execute(f"UPDATE submissions SET {columns} WHERE id = ?", (*fields.values(), submission_id))

    def submissions(self, limit: int = 100) -> list[dict]:
        """Newest first."""
        with self._connect() as db:
            rows = db.execute("SELECT * FROM submissions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{**row, "doubtful": json.loads(row["doubtful"] or "[]")} for row in map(dict, rows)]

    def mark_interrupted(self) -> None:
        """Call when the bot starts: whatever was still in progress died with the previous run."""
        with self._connect() as db:
            db.execute(
                "UPDATE submissions SET status = ?, problem = 'interrupted', finished_at = ? WHERE status IN (?, ?)",
                (Status.FAILED, now(), Status.RECEIVED, Status.READING),
            )

    # --- log ---

    def add_log(self, level: str, logger: str, message: str) -> None:
        with self._connect() as db:
            line = db.execute(
                "INSERT INTO log (at, level, logger, message) VALUES (?, ?, ?, ?)", (now(), level, logger, message)
            ).lastrowid
            db.execute("DELETE FROM log WHERE id <= ?", (line - MAX_LOG_LINES,))

    def logs(self, limit: int = 200) -> list[dict]:
        """Newest first."""
        with self._connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM log ORDER BY id DESC LIMIT ?", (limit,))]

    # --- state, e.g. the bot's heartbeat ---

    def set_state(self, key: str, value: str) -> None:
        with self._connect() as db:
            db.execute("INSERT OR REPLACE INTO state (key, value) VALUES (?, ?)", (key, value))

    def state(self, key: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None


class RedactingFormatter(logging.Formatter):
    """Replaces secrets in the finished text, tracebacks included (a rejected token is quoted in its error)."""

    def __init__(self, fmt: str, secrets: Iterable[str]):
        super().__init__(fmt)
        self._secrets = [secret for secret in secrets if secret]

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        for secret in self._secrets:
            text = text.replace(secret, "[secret]")
        return text


class ActivityLogHandler(logging.Handler):
    def __init__(self, store: ActivityStore):
        super().__init__()
        self._store = store

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._store.add_log(record.levelname, record.name, self.format(record))
        except Exception:  # logging must never take the bot down
            self.handleError(record)
