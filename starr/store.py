"""All data is in one SQLite file: claims, pages and the audit trail.

The queue is also in this file, so a claim is not lost when the server stops.
"""
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

TABLES = """
CREATE TABLE IF NOT EXISTS claims (
    number INTEGER PRIMARY KEY AUTOINCREMENT,  -- order of arrival
    claim_id TEXT UNIQUE NOT NULL,
    policy_number TEXT NOT NULL,
    request TEXT NOT NULL,                     -- what was sent to us, as JSON
    status TEXT NOT NULL,                      -- queued, processing, ready, failed
    step TEXT NOT NULL DEFAULT '',             -- progress, for example 'page 3 of 5'
    attempts INTEGER NOT NULL DEFAULT 0,
    result TEXT,                               -- the full result, as JSON
    evidence TEXT,                             -- what fraud checks on later claims need, as JSON
    received_at TEXT NOT NULL,
    ready_at TEXT
);
CREATE TABLE IF NOT EXISTS events (            -- audit trail: rows are only added
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id TEXT NOT NULL, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT, 'the audit trail cannot change'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'the audit trail cannot change'); END;
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Store:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.folder / "starr.db", check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(TABLES)

    def run(self, sql, *values) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(sql, values).fetchall()

    def log(self, claim_id, actor, action, **detail):
        self.run("INSERT INTO events (claim_id, at, actor, action, detail) VALUES (?,?,?,?,?)", claim_id, now(), actor, action,
                 json.dumps(detail, ensure_ascii=False, default=str))

    def events(self, claim_id) -> list[dict]:
        return [dict(r) | {"detail": json.loads(r["detail"])} for r in self.run("SELECT * FROM events WHERE claim_id=? ORDER BY id", claim_id)]

    def claim(self, claim_id) -> sqlite3.Row | None:
        return next(iter(self.run("SELECT * FROM claims WHERE claim_id=?", claim_id)), None)

    def add(self, claim_id, policy_number, request: dict) -> str:
        """Put a claim in the queue. The same request sent again does not create new work."""
        text = json.dumps(request, sort_keys=True)
        with self.lock:
            old = self.claim(claim_id)
            if old and old["request"] == text and old["status"] != "failed":
                self.log(claim_id, "system", "same request received again")
                return "same"
            if old:  # new files for a known claim: process again, but keep its place in the order of arrival
                self.run("UPDATE claims SET policy_number=?, request=?, status='queued', step='', attempts=0, result=NULL, evidence=NULL, "
                         "ready_at=NULL WHERE claim_id=?", policy_number, text, claim_id)
            else:
                self.run("INSERT INTO claims (claim_id, policy_number, request, status, received_at) VALUES (?,?,?,'queued',?)",
                         claim_id, policy_number, text, now())
            self.log(claim_id, "system", "received again" if old else "received", request=request)
            return "again" if old else "new"

    def take(self) -> sqlite3.Row | None:
        """The oldest claim that waits. Claims are processed in order, because a duplicate is found on the later claim."""
        with self.lock:
            row = next(iter(self.run("SELECT claim_id FROM claims WHERE status='queued' ORDER BY number LIMIT 1")), None)
            if row is None:
                return None
            self.run("UPDATE claims SET status='processing', attempts=attempts+1 WHERE claim_id=?", row["claim_id"])
            return self.claim(row["claim_id"])

    def recover(self) -> int:
        """After a restart, a claim that was in work goes back to the queue."""
        rows = self.run("SELECT claim_id FROM claims WHERE status='processing'")
        for r in rows:
            self.log(r["claim_id"], "system", "back in the queue after a restart")
        self.run("UPDATE claims SET status='queued', step='' WHERE status='processing'")
        return len(rows)

    # A claim can be sent again with new files while it is in work. The check on 'request' keeps the old result out.
    def progress(self, claim, step):
        self.run("UPDATE claims SET step=? WHERE claim_id=? AND request=?", step, claim["claim_id"], claim["request"])

    def retry(self, claim):
        self.run("UPDATE claims SET status='queued', step='' WHERE claim_id=? AND request=? AND status='processing'",
                 claim["claim_id"], claim["request"])

    def finish(self, claim, status, result: dict, evidence: dict | None = None):
        self.run("UPDATE claims SET status=?, step='', result=?, evidence=?, ready_at=? WHERE claim_id=? AND request=? AND status='processing'",
                 status, json.dumps(result, ensure_ascii=False, default=str),
                 json.dumps(evidence, ensure_ascii=False, default=str) if evidence else None, now(), claim["claim_id"], claim["request"])

    def earlier(self, claim) -> list[dict]:
        return [json.loads(r["evidence"]) for r in
                self.run("SELECT evidence FROM claims WHERE number<? AND evidence IS NOT NULL ORDER BY number", claim["number"])]
