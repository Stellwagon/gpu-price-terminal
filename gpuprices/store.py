"""SQLite cache. The UI reads only from here; it never calls a provider."""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from .models import Quote

SCHEMA = """
CREATE TABLE IF NOT EXISTS quotes (
    source TEXT, section TEXT, gpu TEXT, tier TEXT,
    usd_per_gpu_hr REAL, gpus_per_unit INTEGER,
    region TEXT, provider TEXT, raw_name TEXT,
    low REAL, n_offers INTEGER, fetched_at TEXT
);
CREATE INDEX IF NOT EXISTS quotes_src_time ON quotes(source, fetched_at);
CREATE INDEX IF NOT EXISTS quotes_gpu_time ON quotes(gpu, fetched_at);
CREATE INDEX IF NOT EXISTS quotes_time ON quotes(fetched_at);
-- Daily closing price per row and per chip index (local calendar day), for 1D/1W/1M/YTD.
CREATE TABLE IF NOT EXISTS closes (day TEXT, key TEXT, price REAL, PRIMARY KEY (day, key));
CREATE TABLE IF NOT EXISTS source_state (
    source TEXT PRIMARY KEY,
    last_ok REAL, last_attempt REAL, next_allowed REAL,
    fail_count INTEGER DEFAULT 0, last_error TEXT,
    etag TEXT, last_modified TEXT, stale INTEGER DEFAULT 0
);
"""


class Store:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        # timeout: the fetcher thread and the UI server share the file.
        self.db = sqlite3.connect(path, timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # --- quotes -----------------------------------------------------------
    def save_snapshot(self, source: str, quotes: list[Quote]) -> None:
        """Append a full snapshot. History is kept for charts later.

        Every row of one snapshot gets the same fetched_at: latest() selects a
        snapshot by its timestamp, and quotes built over several seconds (AWS
        streams a large file) would otherwise be partly dropped."""
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.db.executemany(
            "INSERT INTO quotes VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [(q.source, q.section, q.gpu, q.tier, q.usd_per_gpu_hr, q.gpus_per_unit,
              q.region, q.provider, q.raw_name, q.low, q.n_offers, ts) for q in quotes],
        )
        self.db.commit()

    def latest(self, before: str | None = None) -> list[sqlite3.Row]:
        """Most recent snapshot per source (optionally as of a time)."""
        w = "WHERE fetched_at < ?" if before else ""
        return self.db.execute(
            f"""SELECT q.* FROM quotes q
               JOIN (SELECT source, MAX(fetched_at) t FROM quotes {w} GROUP BY source) m
               ON q.source = m.source AND q.fetched_at = m.t""", (before,) if before else ()
        ).fetchall()

    def first_time(self) -> str | None:
        return self.db.execute("SELECT MIN(fetched_at) FROM quotes").fetchone()[0]

    def closed_days(self, version: int = 1) -> set:
        """Days already closed by this version of the close calculation (a new
        version recomputes old days, e.g. when new kinds of closes are added)."""
        return {r[0] for r in self.db.execute("SELECT day FROM closes WHERE key = ?", (f"META|v{version}",))}

    def save_closes(self, day: str, prices: dict) -> None:
        self.db.executemany("INSERT OR REPLACE INTO closes VALUES (?,?,?)",
                            [(day, k, v) for k, v in prices.items() if v is not None])
        self.db.commit()

    def closes(self, key_prefix: str = "") -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM closes WHERE key >= ? AND key < ? ORDER BY day",
                               (key_prefix, key_prefix + "\uffff")).fetchall()

    def history(self, since_iso: str, gpu: str | None = None) -> list[sqlite3.Row]:
        """Every snapshot row since a time, plus each source's last snapshot before it
        (listed prices only get a new row when they change, so that row is the
        starting value of the window). Ordered oldest first."""
        g = " AND gpu = ?" if gpu else ""
        args = (since_iso, gpu) if gpu else (since_iso,)
        before = self.db.execute(
            f"""SELECT q.* FROM quotes q
                JOIN (SELECT source, MAX(fetched_at) t FROM quotes WHERE fetched_at < ? GROUP BY source) m
                ON q.source = m.source AND q.fetched_at = m.t WHERE 1=1{g}""", args).fetchall()
        after = self.db.execute(
            f"SELECT * FROM quotes WHERE fetched_at >= ?{g} ORDER BY fetched_at", args).fetchall()
        return list(before) + list(after)

    def version(self) -> tuple:
        """Changes whenever a snapshot or source state is written."""
        a = self.db.execute("SELECT MAX(rowid) FROM quotes").fetchone()[0]
        b = self.db.execute("SELECT MAX(last_attempt) FROM source_state").fetchone()[0]
        return (a, b)

    def all_states(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM source_state").fetchall()

    # --- per-source scheduling state --------------------------------------
    def state(self, source: str) -> sqlite3.Row:
        self.db.execute("INSERT OR IGNORE INTO source_state(source) VALUES (?)", (source,))
        return self.db.execute("SELECT * FROM source_state WHERE source=?", (source,)).fetchone()

    def mark_ok(self, source: str, next_allowed: float, etag=None, last_modified=None) -> None:
        now = time.time()
        self.db.execute(
            """UPDATE source_state SET last_ok=?, last_attempt=?, next_allowed=?, fail_count=0,
               last_error=NULL, stale=0, etag=COALESCE(?, etag), last_modified=COALESCE(?, last_modified)
               WHERE source=?""",
            (now, now, next_allowed, etag, last_modified, source),
        )
        self.db.commit()

    def mark_fail(self, source: str, error: str, next_allowed: float, stale: bool) -> None:
        self.db.execute(
            """UPDATE source_state SET last_attempt=?, next_allowed=?, fail_count=fail_count+1,
               last_error=?, stale=? WHERE source=?""",
            (time.time(), next_allowed, error[:500], int(stale), source),
        )
        self.db.commit()
