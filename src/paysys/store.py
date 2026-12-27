"""SQLite persistence with real transactions.

One connection per thread on a file database in WAL mode. Every write goes through `tx()`,
which takes SQLite's write lock up front (BEGIN IMMEDIATE), so balance checks and the postings
that depend on them are serialized: two payouts cannot both pass a balance check (FM-04).
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (id TEXT PRIMARY KEY, api_key TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS accounts (
  id TEXT PRIMARY KEY, tenant_id TEXT, kind TEXT NOT NULL, currency TEXT NOT NULL,
  status TEXT NOT NULL, balance INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entries (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, transfer_id TEXT,
  kind TEXT NOT NULL, corrects TEXT, created_at TEXT NOT NULL,
  prev_hash TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS postings (
  entry_id TEXT NOT NULL, account_id TEXT NOT NULL, amount INTEGER NOT NULL, currency TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS postings_account ON postings(account_id);
CREATE TABLE IF NOT EXISTS transfers (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL,
  source_account TEXT NOT NULL, destination TEXT NOT NULL, amount INTEGER NOT NULL,
  fee INTEGER NOT NULL, currency TEXT NOT NULL, failure TEXT, version INTEGER NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS idempotency (
  tenant_id TEXT NOT NULL, key TEXT NOT NULL, request_hash TEXT NOT NULL, state TEXT NOT NULL,
  status_code INTEGER, response TEXT, PRIMARY KEY (tenant_id, key));
CREATE TABLE IF NOT EXISTS outbox (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, topic TEXT NOT NULL,
  key TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL, published_at TEXT);
CREATE TABLE IF NOT EXISTS inbox (consumer TEXT NOT NULL, event_id TEXT NOT NULL,
  PRIMARY KEY (consumer, event_id));
CREATE TABLE IF NOT EXISTS deposits (bank_ref TEXT PRIMARY KEY, transfer_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS views (transfer_id TEXT PRIMARY KEY, status TEXT NOT NULL,
  version INTEGER NOT NULL);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._local = threading.local()
        self._conn().executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, isolation_level=None, timeout=30,
                                check_same_thread=False)  # fmt: skip
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA busy_timeout=30000")
            c.execute("PRAGMA foreign_keys=ON")
            self._local.conn = c
        return c

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """A write transaction holding the database write lock until commit or rollback."""
        c = self._conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
        except BaseException:
            c.execute("ROLLBACK")
            raise
        else:
            c.execute("COMMIT")

    def read(self) -> sqlite3.Connection:
        """Autocommit connection for reads (each statement sees committed data)."""
        return self._conn()

    def close(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None
