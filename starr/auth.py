"""Login, sessions and roles for officers. Only the Python standard library is used.

Passwords are stored as scrypt hashes and session tokens as SHA-256 hashes, so a stolen database opens nothing.
Add a person: python -m starr.auth add <name> <officer|supervisor> "<Full Name>"
"""
import base64
import getpass
import hashlib
import hmac
import os
import secrets
import sys
import threading
import time

TABLES = """
CREATE TABLE IF NOT EXISTS users (
    name TEXT PRIMARY KEY, full_name TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('officer', 'supervisor')), password TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY, user TEXT NOT NULL, csrf TEXT NOT NULL, started REAL NOT NULL, seen REAL NOT NULL
);
"""
IDLE_SECONDS = 30 * 60
LONGEST_SECONDS = 10 * 3600
SHORTEST_PASSWORD = 12
COST = dict(n=2 ** 15, r=8, p=3, maxmem=64 * 1024 * 1024)  # 32 MB for each check, one of the settings OWASP lists


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    key = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **COST)
    return f"{base64.b64encode(salt).decode()}:{base64.b64encode(key).decode()}"


def password_ok(password: str, stored: str) -> bool:
    return hmac.compare_digest(hash_password(password, base64.b64decode(stored.split(":")[0])), stored)


NOBODY = hash_password(secrets.token_hex(16))  # checked for unknown names, so the answer takes the same time


class TooManyTries(Exception):
    pass


class Auth:
    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock
        store.script(TABLES)
        self.fails: dict[str, list[float]] = {}
        self.lock = threading.Lock()
        self.hashing = threading.Semaphore(2)  # a flood of logins cannot use all the memory

    def add_user(self, name: str, role: str, full_name: str, password: str):
        if len(password) < SHORTEST_PASSWORD:
            raise ValueError(f"The password needs at least {SHORTEST_PASSWORD} characters")
        self.store.run("INSERT INTO users (name, full_name, role, password) VALUES (?,?,?,?) ON CONFLICT(name) DO UPDATE SET "
                       "full_name=excluded.full_name, role=excluded.role, password=excluded.password, active=1", name.lower(), full_name, role, hash_password(password))
        self.store.run("DELETE FROM sessions WHERE user=?", name.lower())

    def recent_fails(self, key: str) -> int:
        self.fails[key] = [t for t in self.fails.get(key, []) if self.clock() - t < 900]
        return len(self.fails[key])

    def login(self, name: str, password: str, address: str) -> tuple[str, dict]:
        """Returns (token, user). 5 wrong tries for a name from one address, or 30 from one address, mean a wait of 15 minutes."""
        name = name.strip().lower()[:100]
        keys = {f"{address}|{name}": 5, address: 30}
        with self.lock:
            if any(self.recent_fails(k) >= limit for k, limit in keys.items()):
                raise TooManyTries()
            for k in keys:  # counted before the check, so many tries at the same moment do not pass
                self.fails[k].append(self.clock())
        row = next(iter(self.store.run("SELECT * FROM users WHERE name=? AND active=1", name)), None)
        with self.hashing:
            right = password_ok(password[:200], row["password"] if row else NOBODY)
        if not (row and right):
            self.store.log("", name if row else "unknown", "login refused", address=address)
            return "", {}
        with self.lock:
            self.fails.pop(f"{address}|{name}", None)
            self.fails[address] = self.fails.get(address, [])[:-1]
        token, now = secrets.token_urlsafe(32), self.clock()
        self.store.run("DELETE FROM sessions WHERE seen<? OR started<?", now - IDLE_SECONDS, now - LONGEST_SECONDS)
        self.store.run("INSERT INTO sessions VALUES (?,?,?,?,?)", self.digest(token), name, secrets.token_urlsafe(32), now, now)
        self.store.log("", name, "login", address=address)
        return token, self.user(token)

    @staticmethod
    def digest(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def user(self, token: str | None) -> dict | None:
        """The person behind a session, or None."""
        if not token:
            return None
        now = self.clock()
        row = next(iter(self.store.run(
            "SELECT s.csrf, s.seen, u.name, u.full_name, u.role FROM sessions s JOIN users u ON u.name=s.user "
            "WHERE s.token_hash=? AND u.active=1 AND s.seen>? AND s.started>?", self.digest(token), now - IDLE_SECONDS, now - LONGEST_SECONDS)), None)
        if row is None:
            return None
        if now - row["seen"] > 60:
            self.store.run("UPDATE sessions SET seen=? WHERE token_hash=?", now, self.digest(token))
        return {k: row[k] for k in ("name", "full_name", "role", "csrf")}

    def logout(self, token: str, name: str):
        self.store.run("DELETE FROM sessions WHERE token_hash=?", self.digest(token))
        self.store.log("", name, "logout")


if __name__ == "__main__":
    from starr.store import Store
    if len(sys.argv) != 5 or sys.argv[1] != "add":
        sys.exit(__doc__)
    typed = getpass.getpass("Password (it is not shown): ")
    if typed != getpass.getpass("The same password again: "):
        sys.exit("The two passwords are different")
    Auth(Store(os.environ.get("STARR_DATA") or "data")).add_user(sys.argv[2], sys.argv[3], sys.argv[4], typed)
    print("Saved")
