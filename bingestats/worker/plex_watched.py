"""Plex's own watched flags, for every user (docs/specs/plex-watched.md). Runs as the
`plex_watched_sync` job.

Plex keeps watched state per account, so each user's flags have to be read with that
user's token. Tokens, in order: one pasted in Settings, the owner's own token, the
per-server token plex.tv gives the owner for each shared user, or a Plex Home user's
token from plex.tv's switch-user call. Tokens found automatically are held for this
job only and never stored. Nothing is ever written to Plex.

Each user's rows are replaced whole, so unmarking in Plex clears the flag on the next
run. A user whose read fails keeps their last good rows.
"""
from __future__ import annotations

import logging
import sqlite3
import time
from typing import Callable

from .. import db
from ..plex.client import PlexAuthError, PlexClient, PlexError
from ..plex.parse import TYPE_NUMBERS, parse_shared_servers, parse_watched_page
from ..services import settings

log = logging.getLogger(__name__)

PAGE = 1000
# What we read per library type: episodes and films. Music is left out.
WATCHED_TYPES = {"show": "episode", "movie": "movie"}
Progress = Callable[[int, str], None]


class _NoToken(Exception):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


def sync_watched(conn: sqlite3.Connection, client: PlexClient, progress: Progress | None = None,
                 clock: Callable[[], float] = time.time) -> dict:
    progress = progress or (lambda p, m: None)
    if not settings.get(conn, "plex.watched_sync"):
        return {"skipped": "The Plex watched sync is off"}
    now = int(clock())
    users = [dict(r) for r in conn.execute(
        "SELECT id, username, is_owner, is_home, plex_uuid, plex_protected FROM users WHERE is_active = 1 ORDER BY id")]
    libraries = [dict(r) for r in conn.execute(
        "SELECT id, name, type FROM libraries WHERE is_active = 1 AND type IN ('show', 'movie') ORDER BY id")]
    pasted = {r["user_id"]: r["token"] for r in conn.execute(
        "SELECT user_id, token FROM plex_user_tokens WHERE source = 'manual' AND token IS NOT NULL")}
    shared = _LazyShared(conn, client)
    result = {"users": len(users), "ok": 0, "failed": 0, "no_token": 0, "items": 0}
    for n, u in enumerate(users):
        name = u["username"] or str(u["id"])
        progress(int(n / max(len(users), 1) * 95), f"{name}: finding a token")
        try:
            token, method = _token_for(u, pasted, client, shared)
        except _NoToken as e:
            _status(conn, u["id"], status=e.status, method=None, error=str(e), now=now)
            result["no_token"] += 1
            continue
        progress(int(n / max(len(users), 1) * 95), f"{name}: reading watched items")
        try:
            rows = _read(client.as_user(token) if token != client.token else client, libraries)
        except PlexAuthError:
            _status(conn, u["id"], status="failed", method=method, error="Plex rejected this user's token", now=now)
            result["failed"] += 1
            continue
        except PlexError as e:
            _status(conn, u["id"], status="failed", method=method, error=str(e), now=now)
            result["failed"] += 1
            continue
        with db.transaction(conn):
            conn.execute("DELETE FROM plex_watched WHERE user_id = ?", (u["id"],))
            conn.executemany(
                "INSERT OR REPLACE INTO plex_watched (user_id, rating_key, guid, media_type, view_count, last_viewed_at, "
                "synced_at) VALUES (?, ?, COALESCE((SELECT guid FROM media_items WHERE rating_key = ?), ?), ?, ?, ?, ?)",
                [(u["id"], r["rating_key"], r["rating_key"], r["guid"], r["type"], r["view_count"],
                  r["last_viewed_at"], now) for r in rows])
            _status(conn, u["id"], status="ok", method=method, error=None, now=now, items=len(rows), synced=True)
        result["ok"] += 1
        result["items"] += len(rows)
    settings.set(conn, "plex.watched_last_sync_at", now)
    from ..services import completion
    completion.clear_cache()
    progress(100, "Done")
    return result


class _LazyShared:
    """Shared users' tokens: one plex.tv call, made only if someone needs it."""
    def __init__(self, conn, client):
        self.conn, self.client, self._map, self.error = conn, client, None, None

    def get(self, user_id: int) -> str | None:
        if self._map is None:
            self._map = {}
            row = self.conn.execute("SELECT machine_id FROM servers ORDER BY id LIMIT 1").fetchone()
            if row and row["machine_id"]:
                try:
                    self._map = parse_shared_servers(self.client.plextv(
                        f"/api/servers/{row['machine_id']}/shared_servers", accept="application/xml"))
                except (PlexError, ValueError, SyntaxError) as e:   # ET.ParseError is a SyntaxError
                    self.error = str(e)
                    log.warning("shared users' tokens: %s", e)
        return self._map.get(user_id)


def _token_for(u: dict, pasted: dict, client: PlexClient, shared: _LazyShared) -> tuple[str, str]:
    if u["id"] in pasted:
        return pasted[u["id"]], "manual"
    if u["is_owner"]:
        return client.token, "owner"
    token = shared.get(u["id"])
    if token:
        return token, "shared"
    if u["is_home"] and u["plex_uuid"]:
        if u["plex_protected"]:
            raise _NoToken("needs_token", "This Home user has a PIN: paste their token")
        try:
            token = client.home_switch(u["plex_uuid"])
        except PlexError as e:
            raise _NoToken("needs_token", f"Couldn't switch to this Home user ({e}): paste their token") from e
        if token:
            return token, "home"
    if shared.error:
        raise _NoToken("no_token", f"Couldn't read shared users from plex.tv ({shared.error})")
    raise _NoToken("no_token", "No token for this user: paste one")


def _read(uc: PlexClient, libraries: list[dict]) -> list[dict]:
    """Every watched episode and film this token can see. A library this user can't see (403/404)
    is skipped; any other failure fails the user, so a blip never wipes their flags."""
    out: dict[int, dict] = {}
    for lib in libraries:
        plex_type = TYPE_NUMBERS[WATCHED_TYPES[lib["type"]]]
        start, filtered = 0, True
        while True:
            try:
                page = uc.section_watched(lib["id"], plex_type, start, PAGE, filtered=filtered)
            except PlexAuthError:
                raise
            except PlexError as e:
                if e.status == 400 and filtered:          # a Plex that won't take the viewCount filter
                    filtered = False
                    continue
                if e.status in (403, 404):
                    break
                raise
            items, total = parse_watched_page(page)
            for it in items:
                out[it["rating_key"]] = it
            start += PAGE
            if not (page.get("MediaContainer") or {}).get("Metadata") or start >= total:
                break
    return list(out.values())


def _status(conn, user_id: int, *, status: str, method: str | None, error: str | None, now: int,
            items: int | None = None, synced: bool = False) -> None:
    conn.execute(
        "INSERT INTO plex_user_tokens (user_id, method, status, error, checked_at, watched_items, synced_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET method = excluded.method, "
        "status = excluded.status, error = excluded.error, checked_at = excluded.checked_at, "
        "watched_items = COALESCE(excluded.watched_items, plex_user_tokens.watched_items), "
        "synced_at = COALESCE(excluded.synced_at, plex_user_tokens.synced_at)",
        (user_id, method, status, error, now, items, now if synced else None))
