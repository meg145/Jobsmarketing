"""SQLite history: remembers every posting so each run can tell what is new."""
from __future__ import annotations

import sqlite3
from datetime import date

from .models import Job, is_city_spam, job_key

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    key TEXT PRIMARY KEY,
    source TEXT, company TEXT, title TEXT, location TEXT, url TEXT,
    description TEXT, posted_at TEXT, remote INTEGER, salary TEXT, categories TEXT,
    first_seen TEXT NOT NULL, last_seen TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_last_seen ON jobs(last_seen);
"""


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        if self.db.execute("PRAGMA user_version").fetchone()[0] < 1:
            self.rekey()

    def rekey(self):
        """Recompute every key with the current job_key and merge rows that now collide
        (keeps the earliest first_seen and latest last_seen)."""
        rows = [dict(r) for r in self.db.execute("SELECT * FROM jobs ORDER BY first_seen, rowid")]
        merged: dict[str, dict] = {}
        for r in rows:
            if is_city_spam(r["source"], r["title"]):
                r["location"] = ""
            k = job_key(r["company"], r["title"])
            if k in merged:
                m = merged[k]
                m["last_seen"] = max(m["last_seen"], r["last_seen"])
                if not m["location"]:
                    m["location"] = r["location"]
            else:
                r["key"] = k
                merged[k] = r
        cols = list(rows[0].keys()) if rows else []
        with self.db:
            self.db.execute("DELETE FROM jobs")
            for r in merged.values():
                self.db.execute(f"INSERT INTO jobs ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                                [r[c] for c in cols])
            self.db.execute("PRAGMA user_version = 1")

    def upsert(self, jobs: list[Job], today: str | None = None) -> list[Job]:
        """Save jobs; return the ones never seen before."""
        today = today or date.today().isoformat()
        new = []
        with self.db:
            for j in jobs:
                row = self.db.execute("SELECT key FROM jobs WHERE key=?", (j.key,)).fetchone()
                if row:
                    self.db.execute(
                        "UPDATE jobs SET last_seen=?, url=?, location=?, categories=?, salary=COALESCE(NULLIF(?, ''), salary) "
                        "WHERE key=?", (today, j.url, j.location, ",".join(j.categories), j.salary, j.key))
                else:
                    new.append(j)
                    self.db.execute(
                        "INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (j.key, j.source, j.company, j.title, j.location, j.url, "",
                         j.posted_at, int(j.remote), j.salary, ",".join(j.categories), today, today))
        return new

    def active(self, since: str) -> list[dict]:
        """Jobs seen on or after `since` (i.e. still posted recently)."""
        rows = self.db.execute(
            "SELECT * FROM jobs WHERE last_seen >= ? ORDER BY first_seen DESC, company, title", (since,))
        return [dict(r) for r in rows]

    def close(self):
        self.db.close()
