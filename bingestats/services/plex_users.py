"""Settings → Plex users: whose watched flags Binge can read from Plex, and pasted tokens
(docs/specs/plex-watched.md).

Most users need nothing here: the worker finds the owner's, shared users' and Plex Home
users' tokens itself. A pasted token is for a PIN-protected Home user, or anyone the
automatic lookup can't reach. Pasted tokens are as secret as `plex.token`: nothing here
ever returns one, only whether there is one and its last four characters.
"""
from __future__ import annotations

import sqlite3
import time

from ..plex.client import PlexAuthError, PlexError
from . import activity, jobs, settings

METHOD_LABELS = {"owner": "Owner", "shared": "Automatic (shared)", "home": "Automatic (Home)", "manual": "Pasted"}
STATUS_LABELS = {"ok": "OK", "needs_token": "Needs token", "no_token": "No token", "failed": "Failed",
                 "pending": "Pending"}


def view(conn: sqlite3.Connection) -> dict:
    rows = []
    for r in conn.execute(
            "SELECT u.id, u.username, u.friendly_name, u.is_owner, u.is_home, u.plex_protected, "
            "t.token, t.source, t.method, t.status, t.error, t.watched_items, t.checked_at, t.synced_at "
            "FROM users u LEFT JOIN plex_user_tokens t ON t.user_id = u.id WHERE u.is_active = 1 "
            "ORDER BY u.is_owner DESC, COALESCE(u.friendly_name, u.username) COLLATE NOCASE"):
        pasted = r["source"] == "manual" and bool(r["token"])
        method = "manual" if pasted else r["method"] or ("owner" if r["is_owner"] else None)
        status = r["status"] or "pending"
        rows.append({
            "user_id": r["id"], "name": r["friendly_name"] or r["username"] or str(r["id"]), "username": r["username"],
            "is_owner": bool(r["is_owner"]), "is_home": bool(r["is_home"]), "protected": bool(r["plex_protected"]),
            "has_token": pasted, "last4": r["token"][-4:] if pasted else None,
            "method": method, "method_label": METHOD_LABELS.get(method, "None"),
            "status": status, "status_label": STATUS_LABELS[status], "error": r["error"],
            "watched_items": r["watched_items"], "checked_at": r["checked_at"], "synced_at": r["synced_at"],
        })
    return {"enabled": bool(settings.get(conn, "plex.watched_sync")),
            "every_h": int(settings.get(conn, "plex.watched_sync_h")),
            "last_sync_at": settings.get(conn, "plex.watched_last_sync_at"),
            "job": jobs.latest(conn, "plex_watched_sync"), "users": rows}


def save_settings(conn: sqlite3.Connection, form) -> None:
    settings.set(conn, "plex.watched_sync", form.get("plex.watched_sync") == "on")
    settings.set(conn, "plex.watched_sync_h", form.get("plex.watched_sync_h") or 6)


def check_token(conn: sqlite3.Connection, user_id: int, token: str) -> None:
    """Raise ValueError unless this token is this user's and can see the server: plex.tv must say the
    account is this user (so Sarah's token can't be saved against Marc), and the server must answer it."""
    client = activity.plex_client(conn)
    if client is None:
        raise ValueError("Connect Plex first")
    uc = client.as_user(token)
    try:
        account = uc.plextv("/api/v2/user")
    except PlexAuthError:
        raise ValueError("plex.tv doesn't recognise that token") from None
    except PlexError as e:
        raise ValueError(f"Couldn't check the token with plex.tv ({e})") from None
    try:
        account_id = int((account or {}).get("id"))
    except (TypeError, ValueError):
        raise ValueError("plex.tv didn't say whose token that is") from None
    if account_id != user_id:
        raise ValueError("That token belongs to a different Plex account")
    try:
        uc.sections()
    except PlexAuthError:
        raise ValueError("Your Plex server won't accept that token: is the server shared with this user?") from None
    except PlexError as e:
        raise ValueError(f"Couldn't reach your Plex server with that token ({e})") from None


def save_token(conn: sqlite3.Connection, user_id: int, token: str, now: float | None = None) -> int:
    """Check and store a pasted token, then queue a sync. Returns the job id."""
    token = (token or "").strip()
    if conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
        raise LookupError("No such user")
    if not token or len(token) < 10 or len(token) > 200 or any(c.isspace() for c in token):
        raise ValueError("That doesn't look like a Plex token")
    check_token(conn, user_id, token)
    conn.execute(
        "INSERT INTO plex_user_tokens (user_id, token, source, method, status, error, checked_at) "
        "VALUES (?, ?, 'manual', 'manual', 'pending', NULL, ?) ON CONFLICT(user_id) DO UPDATE SET "
        "token = excluded.token, source = 'manual', method = 'manual', status = 'pending', error = NULL, "
        "checked_at = excluded.checked_at", (user_id, token, int(now or time.time())))
    return jobs.ensure(conn, "plex_watched_sync")


def remove_token(conn: sqlite3.Connection, user_id: int) -> bool:
    """Forget a pasted token; the next sync goes back to finding one automatically."""
    cur = conn.execute("UPDATE plex_user_tokens SET token = NULL, source = 'auto', method = NULL, status = 'pending', "
                       "error = NULL WHERE user_id = ? AND source = 'manual'", (user_id,))
    return cur.rowcount > 0
