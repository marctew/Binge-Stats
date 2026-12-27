"""Login lockout (Design Uniformity APP-STANDARD 4 and 9).

5 wrong passwords in 15 minutes from one address, or for one username, locks that key out for
15 minutes. A guess is counted before its password is checked: checking is slow on purpose, so guesses
sent all at once would otherwise each see a clean count. Kept in SQLite rather than in memory because Binge's web runs two gunicorn workers:
counted per worker (as du_web.Lockout would), a stranger would get twice the tries. Keys are "ip:<address>" and
"user:<lowercased username>". A right password clears both of its keys.
"""
from __future__ import annotations

import sqlite3
import time

from .. import db

MAX_FAILURES = 5
WINDOW_S = 15 * 60
LOCK_S = 15 * 60


def keys(address: str, username: str) -> list[str]:
    out = [f"ip:{address or '?'}"]
    name = (username or "").strip().lower()
    if name:
        out.append(f"user:{name}")
    return out


def wait_s(conn: sqlite3.Connection, keys_: list[str], now: float | None = None) -> int:
    """Seconds until these keys may try again; 0 when none is locked."""
    now = int(now if now is not None else time.time())
    marks = ",".join("?" * len(keys_))
    row = conn.execute(f"SELECT MAX(locked_until) FROM login_lockout WHERE key IN ({marks})", keys_).fetchone()
    return max(0, (row[0] or 0) - now)


def begin(conn: sqlite3.Connection, keys_: list[str], now: float | None = None) -> int:
    """Before checking a password: seconds to wait if a key is locked, else 0 with this try counted as wrong. The
    fifth inside the window locks its keys, so nothing else is checked meanwhile. If it's right, call `succeeded`."""
    now = int(now if now is not None else time.time())
    with db.transaction(conn):                     # the look and the count in one step, across both workers
        wait = wait_s(conn, keys_, now)
        if not wait:
            _count(conn, keys_, now)
    return wait


def _count(conn: sqlite3.Connection, keys_: list[str], now: int) -> None:
    conn.execute("DELETE FROM login_lockout WHERE locked_until <= ? AND first_at < ?", (now, now - WINDOW_S))
    for key in keys_:
        row = conn.execute("SELECT failures, first_at FROM login_lockout WHERE key = ?", (key,)).fetchone()
        if row is None or row["first_at"] < now - WINDOW_S:
            failures, first_at = 1, now
        else:
            failures, first_at = row["failures"] + 1, row["first_at"]
        locked_until = 0
        if failures >= MAX_FAILURES:
            failures, locked_until = 0, now + LOCK_S
        conn.execute(
            "INSERT INTO login_lockout (key, failures, first_at, locked_until) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET failures = excluded.failures, first_at = excluded.first_at, "
            "locked_until = excluded.locked_until", (key, failures, first_at, locked_until))


def succeeded(conn: sqlite3.Connection, keys_: list[str]) -> None:
    marks = ",".join("?" * len(keys_))
    conn.execute(f"DELETE FROM login_lockout WHERE key IN ({marks})", keys_)


def describe(wait: int) -> str:
    mins = max(1, -(-wait // 60))
    return f"Too many wrong passwords. Try again in {mins} minute{'s' if mins != 1 else ''}."
