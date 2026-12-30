"""What the gateway must not forget, in one SQLite file.

    queue     records waiting for their moment, sorted by time (the waiting list)
    shelf     cases that may only start in the night
    outgoing  records that happened and are not in S3 yet
    notes     the gateway's name, its pool and how far it has read

Everything the gateway does in one second is one transaction: after a crash the file
holds the state before or after that second, never something between.
"""
import json
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

TABLES = """
CREATE TABLE IF NOT EXISTS queue (
    id INTEGER PRIMARY KEY, due INTEGER NOT NULL, domain TEXT NOT NULL,
    record TEXT NOT NULL, later TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS queue_due ON queue (due, id);
CREATE TABLE IF NOT EXISTS shelf (id INTEGER PRIMARY KEY, item TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outgoing (
    id INTEGER PRIMARY KEY, folder TEXT NOT NULL, line TEXT NOT NULL, file TEXT);
CREATE INDEX IF NOT EXISTS outgoing_file ON outgoing (file);
CREATE TABLE IF NOT EXISTS notes (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@dataclass(frozen=True)
class Waiting:
    """One record of the waiting list. ``later`` holds ``[due, domain, record]``
    for everything that follows this record on another day or hour."""

    due: datetime
    domain: str
    record: dict
    later: list
    id: int | None = None


def dump(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def micros(moment: datetime) -> int:
    return (moment - EPOCH) // timedelta(microseconds=1)


class Ledger:
    def __init__(self, path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        # Transactions are opened and closed by ``together`` only.
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute("PRAGMA synchronous = FULL")
        self.db.executescript(TABLES)

        if self.note("gateway") is None:
            self.set_note("gateway", secrets.token_hex(4))

    @contextmanager
    def together(self):
        """All changes inside are saved, or none of them."""
        self.db.execute("BEGIN IMMEDIATE")

        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

        self.db.execute("COMMIT")

    def close(self) -> None:
        self.db.close()

    # ---- notes ----

    def note(self, name: str) -> str | None:
        row = self.db.execute("SELECT value FROM notes WHERE name = ?", (name,)).fetchone()
        return row[0] if row else None

    def set_note(self, name: str, value) -> None:
        self.db.execute("INSERT OR REPLACE INTO notes VALUES (?, ?)", (name, str(value)))

    # ---- the waiting list ----

    def wait(self, items: list[Waiting]) -> None:
        self.db.executemany(
            "INSERT INTO queue (due, domain, record, later) VALUES (?, ?, ?, ?)",
            [(micros(i.due), i.domain, dump(i.record), dump(i.later)) for i in items])

    def due(self, moment: datetime) -> list[Waiting]:
        """Everything whose moment has come, the oldest first."""
        rows = self.db.execute(
            "SELECT id, due, domain, record, later FROM queue WHERE due <= ? ORDER BY due, id",
            (micros(moment),))

        return [Waiting(EPOCH + timedelta(microseconds=due), domain, json.loads(record), json.loads(later), key)
                for key, due, domain, record, later in rows]

    def due_payments(self, moment: datetime) -> int:
        return self.db.execute(
            "SELECT count(*) FROM queue WHERE due <= ? AND domain = 'transactions'",
            (micros(moment),)).fetchone()[0]

    def waiting_payments(self) -> int:
        return self.db.execute(
            "SELECT count(*) FROM queue WHERE domain = 'transactions'").fetchone()[0]

    def done(self, items: list[Waiting]) -> None:
        self.db.executemany("DELETE FROM queue WHERE id = ?", [(i.id,) for i in items])

    # ---- the shelf ----

    def shelve(self, item: dict) -> None:
        self.db.execute("INSERT INTO shelf (item) VALUES (?)", (dump(item),))

    def shelved(self) -> tuple[int, dict] | None:
        row = self.db.execute("SELECT id, item FROM shelf ORDER BY id LIMIT 1").fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def unshelve(self, key: int) -> None:
        self.db.execute("DELETE FROM shelf WHERE id = ?", (key,))

    # ---- the way to S3 ----

    def send_out(self, rows: list[tuple[str, dict]]) -> None:
        """``(folder, record)``: the record belongs in a file of this folder."""
        self.db.executemany("INSERT INTO outgoing (folder, line) VALUES (?, ?)",
                            [(folder, dump(record)) for folder, record in rows])

    def seal(self, name: str) -> None:
        """What is there now becomes the files of this name; their content is final."""
        self.db.execute("UPDATE outgoing SET file = ? WHERE file IS NULL", (name,))

    def sealed(self) -> list[str]:
        return [row[0] for row in self.db.execute(
            "SELECT DISTINCT file FROM outgoing WHERE file IS NOT NULL ORDER BY file")]

    def files(self, name: str):
        """``(folder, line)`` of the sealed files, folder by folder."""
        return self.db.execute(
            "SELECT folder, line FROM outgoing WHERE file = ? ORDER BY folder, id", (name,))

    def uploaded(self, name: str) -> None:
        self.db.execute("DELETE FROM outgoing WHERE file = ?", (name,))
