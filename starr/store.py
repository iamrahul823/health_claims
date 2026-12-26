"""All data is in one SQLite file: claims, pages and the audit trail.

The queue is also in this file, so a claim is not lost when the server stops.
"""
import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from starr.diseases import squash

MAX_ATTEMPTS = 3

TABLES = """
CREATE TABLE IF NOT EXISTS claims (
    number INTEGER PRIMARY KEY AUTOINCREMENT,  -- order of arrival
    claim_id TEXT UNIQUE NOT NULL,
    policy_number TEXT NOT NULL,
    request TEXT NOT NULL,                     -- what was sent to us, as JSON
    status TEXT NOT NULL,                      -- queued, processing, ready, failed
    round INTEGER NOT NULL DEFAULT 1,          -- goes up when new files arrive or a supervisor opens the claim again
    source TEXT NOT NULL DEFAULT 'api',        -- api, upload or sample (see starr/samples.py)
    opened_at TEXT,                            -- when an officer first looked at this round
    step TEXT NOT NULL DEFAULT '',             -- progress, for example 'page 3 of 5'
    attempts INTEGER NOT NULL DEFAULT 0,
    result TEXT,                               -- the full result, as JSON
    evidence TEXT,                             -- what fraud checks on later claims need, as JSON
    received_at TEXT NOT NULL,
    ready_at TEXT
);
CREATE TABLE IF NOT EXISTS events (            -- audit trail: rows are only added
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id TEXT NOT NULL, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL,
    hash TEXT NOT NULL                         -- made from this row and the row before it, so a changed row breaks the chain
);
CREATE TRIGGER IF NOT EXISTS events_no_replace BEFORE INSERT ON events WHEN NEW.id IS NOT NULL AND EXISTS (SELECT 1 FROM events WHERE id=NEW.id)
BEGIN SELECT RAISE(ABORT, 'the audit trail cannot change'); END;
CREATE INDEX IF NOT EXISTS events_claim ON events (claim_id);
CREATE TABLE IF NOT EXISTS decisions (         -- one for each round of a claim
    claim_id TEXT NOT NULL, round INTEGER NOT NULL, decision TEXT NOT NULL, payable INTEGER NOT NULL,
    proposed_decision TEXT NOT NULL, proposed_payable INTEGER NOT NULL, reason_code TEXT NOT NULL, reason TEXT NOT NULL,
    clause TEXT NOT NULL DEFAULT '',
    officer TEXT NOT NULL, at TEXT NOT NULL,
    sent TEXT NOT NULL DEFAULT 'waiting',      -- committee (a rejection that needs a supervisor), waiting, confirmed, problem
    reference TEXT NOT NULL DEFAULT '', problem TEXT NOT NULL DEFAULT '', tries INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (claim_id, round)
);
CREATE TABLE IF NOT EXISTS questions (         -- what officers asked the assistant
    id INTEGER PRIMARY KEY, claim_id TEXT NOT NULL, round INTEGER NOT NULL, officer TEXT NOT NULL, at TEXT NOT NULL,
    question TEXT NOT NULL, answer TEXT NOT NULL, seconds REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS letters (           -- exactly what was printed or copied
    id INTEGER PRIMARY KEY, claim_id TEXT NOT NULL, round INTEGER NOT NULL, officer TEXT NOT NULL, at TEXT NOT NULL,
    kind TEXT NOT NULL, language TEXT NOT NULL, letter TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hospitals (         -- in the network or not, as an officer answered it
    name TEXT PRIMARY KEY, shown TEXT NOT NULL, network INTEGER NOT NULL, officer TEXT NOT NULL, at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS letters_claim ON letters (claim_id);
CREATE INDEX IF NOT EXISTS questions_claim ON questions (claim_id);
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
        self.db.execute("PRAGMA recursive_triggers=ON")  # without this, REPLACE deletes a row and no trigger runs
        self.db.executescript(TABLES)

    def script(self, sql):
        with self.lock:
            self.db.executescript(sql)

    def run(self, sql, *values) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(sql, values).fetchall()

    def log(self, claim_id, actor, action, **detail):
        with self.lock:
            last = next((r["hash"] for r in self.run("SELECT hash FROM events ORDER BY id DESC LIMIT 1")), "")
            row = (claim_id, now(), actor, action, json.dumps(detail, ensure_ascii=False, default=str))
            self.run("INSERT INTO events (claim_id, at, actor, action, detail, hash) VALUES (?,?,?,?,?,?)", *row, self.seal(last, row))

    @staticmethod
    def seal(last: str, row: tuple) -> str:
        return hashlib.sha256(json.dumps([last, *row], ensure_ascii=False).encode()).hexdigest()

    def broken_event(self) -> int | None:
        """Check the whole audit trail. Returns the first row that does not fit, or None."""
        last = ""
        for r in self.run("SELECT * FROM events ORDER BY id"):
            if self.seal(last, (r["claim_id"], r["at"], r["actor"], r["action"], r["detail"])) != r["hash"]:
                return r["id"]
            last = r["hash"]
        return None

    def events(self, claim_id) -> list[dict]:
        return [dict(r) | {"detail": json.loads(r["detail"])} for r in self.run("SELECT * FROM events WHERE claim_id=? ORDER BY id", claim_id)]

    def decided(self, claim) -> bool:
        return bool(self.run("SELECT 1 FROM decisions WHERE claim_id=? AND round=?", claim["claim_id"], claim["round"]))

    def claim(self, claim_id) -> sqlite3.Row | None:
        return next(iter(self.run("SELECT * FROM claims WHERE claim_id=?", claim_id)), None)

    def add(self, claim_id, policy_number, request: dict, source="api", actor="system") -> str:
        """Put a claim in the queue. The same request sent again does not create new work.
        The test API has no login, so it cannot touch an uploaded claim or a claim that an officer decided."""
        text = json.dumps(request, sort_keys=True)
        with self.lock:
            old = self.claim(claim_id)
            if old and (old["request"] == text and old["status"] != "failed" or old["source"] != source or self.decided(old)
                        or "before" in json.loads(old["request"])):  # an officer added pages to it
                self.log(claim_id, "system", "same request received again" if old["request"] == text else "new files refused")
                return "same"
            if old:  # new files for a known claim: process again, but keep its place in the order of arrival
                self.run("UPDATE claims SET policy_number=?, request=?, status='queued', round=round+1, opened_at=NULL, step='', attempts=0, result=NULL, evidence=NULL, "
                         "ready_at=NULL WHERE claim_id=?", policy_number, text, claim_id)
            else:
                self.run("INSERT INTO claims (claim_id, policy_number, request, status, source, received_at) VALUES (?,?,?,'queued',?,?)",
                         claim_id, policy_number, text, source, now())
            self.log(claim_id, actor, "received again" if old else "received", files=len(request.get("files", request.get("uploads", []))), policy_number=policy_number)
            return "again" if old else "new"

    def add_pages(self, row, uploads: list[str], actor) -> bool:
        """The hospital's reply. The pages that were read stay, and a new round starts. False: the claim changed in the meantime."""
        result, old = json.loads(row["result"]), json.loads(row["request"])
        request = {"uploads": uploads, "policy_number": row["policy_number"], "before": {k: result[k] for k in ("pages", "work")}, "files_before": old.get("files_before", []) + old.get("files", []) + old.get("uploads", [])}
        with self.lock:
            now_row = self.claim(row["claim_id"])
            if (now_row["round"], now_row["status"], now_row["result"]) != (row["round"], "ready", row["result"]):
                return False
            self.run("UPDATE claims SET request=?, status='queued', round=round+1, opened_at=NULL, step='', attempts=0, result=NULL, evidence=NULL, ready_at=NULL WHERE claim_id=?",
                     json.dumps(request, sort_keys=True, ensure_ascii=False), row["claim_id"])
            self.log(row["claim_id"], actor, "reply added", files=len(uploads))
        return True

    def replace_result(self, row, result: dict, evidence: dict) -> bool:
        """After a correction. The round goes up, so a second officer cannot decide on the old numbers."""
        with self.lock:
            now_row = self.claim(row["claim_id"])
            if (now_row["round"], now_row["result"]) != (row["round"], row["result"]) or self.decided(now_row):
                return False
            dump = lambda x: json.dumps(x, ensure_ascii=False, default=str)
            self.run("UPDATE claims SET result=?, evidence=?, round=round+1 WHERE claim_id=?", dump(result), dump(evidence), row["claim_id"])
        return True

    def take(self) -> sqlite3.Row | None:
        """The oldest claim that waits. Claims are processed in order, because a duplicate is found on the later claim. Sample claims wait for all others."""
        with self.lock:
            row = next(iter(self.run("SELECT claim_id FROM claims WHERE status='queued' ORDER BY source='sample', number LIMIT 1")), None)
            if row is None:
                return None
            self.run("UPDATE claims SET status='processing', attempts=attempts+1 WHERE claim_id=?", row["claim_id"])
            return self.claim(row["claim_id"])

    def recover(self) -> int:
        """After a restart, a claim that was in work goes back to the queue."""
        rows = self.run("SELECT claim_id FROM claims WHERE status='processing'")
        for r in rows:
            self.log(r["claim_id"], "system", "back in the queue after a restart")
        # A claim that stops the whole server three times must not block all the others.
        self.run("UPDATE claims SET status='failed', step='' WHERE status='processing' AND attempts>=?", MAX_ATTEMPTS)
        self.run("UPDATE claims SET status='queued', step='' WHERE status='processing'")
        return len(rows)

    # Only an exactly equal name counts: "City Care" and "City Cure" can be two hospitals, and the answer is worth 15%.
    def hospital(self, name: str | None) -> dict | None:
        row = next(iter(self.run("SELECT * FROM hospitals WHERE name=?", squash(name))), None) if name else None
        return dict(row) | {"network": bool(row["network"])} if row else None

    def remember_hospital(self, name: str | None, network: bool, officer: str, claim_id: str):
        if not squash(name):
            return
        with self.lock:
            old = self.hospital(name)
            if old and old["network"] == network:
                return
            self.run("INSERT INTO hospitals (name, shown, network, officer, at) VALUES (?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET shown=excluded.shown, "
                     "network=excluded.network, officer=excluded.officer, at=excluded.at", squash(name), name, int(network), officer, now())
            self.log(claim_id, officer, "hospital network remembered", hospital=name, network=network, before=old["network"] if old else None)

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
        """For the duplicate check. Sample claims are compared only with each other: a real claim must never be called a copy of a sample."""
        rows = self.run("SELECT claim_id, evidence FROM claims WHERE number<? AND evidence IS NOT NULL AND (source='sample')=? ORDER BY number",
                        claim["number"], claim["source"] == "sample")
        if claim["source"] == "sample":  # each set of samples uses the same invented people again, so a set is compared only with itself
            rows = [r for r in rows if r["claim_id"].rstrip("0123456789") == claim["claim_id"].rstrip("0123456789")]
        return [json.loads(r["evidence"]) for r in rows]
