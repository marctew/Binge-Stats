"""Plex's own watched flags (docs/specs/plex-watched.md), for answering "has this person watched it".

Flags come from the `plex_watched_sync` job and live in `plex_watched`, never in `plays`:
they have no duration, device or stream, so watch time, history, binges and Wrapped
never see them. Only the "is it watched" questions do: completion, abandoned, pins
(Ready, Retire, Discover, next up), library health and the item page.

Every function is scoped by user where a user is given, so one person's flags never
show up as another's. With the sync turned off in Settings, there are no flags.
"""
from __future__ import annotations

import sqlite3

from . import settings


def enabled(conn: sqlite3.Connection) -> bool:
    return bool(settings.get(conn, "plex.watched_sync"))


def episodes(conn: sqlite3.Connection, user_id: int | None = None) -> list[sqlite3.Row]:
    """Flagged episodes, shaped like the `plays` columns the completion and pins code reads:
    user_id, guid, started_at (when Plex last saw it watched), grandparent_guid,
    grandparent_rating_key, plus the show's tvdb_id and the episode's rating_key and season_index."""
    if not enabled(conn):
        return []
    where, params = ["w.media_type = 'episode'"], []
    if user_id is not None:
        where.append("w.user_id = ?")
        params.append(user_id)
    return conn.execute(
        "SELECT w.user_id, COALESCE(e.guid, w.guid) AS guid, COALESCE(w.last_viewed_at, 0) AS started_at, "
        "s.guid AS grandparent_guid, e.grandparent_rating_key, s.title AS grandparent_title, s.tvdb_id, "
        "w.rating_key, e.season_index "
        "FROM plex_watched w JOIN media_items e ON e.rating_key = w.rating_key "
        "LEFT JOIN media_items s ON s.rating_key = e.grandparent_rating_key "
        f"WHERE {' AND '.join(where)}", params).fetchall()


def movies(conn: sqlite3.Connection, user_id: int | None = None) -> dict[str, int]:
    """Flagged film guid -> latest last_viewed_at, for one user or everyone."""
    if not enabled(conn):
        return {}
    where, params = ["w.media_type = 'movie'"], []
    if user_id is not None:
        where.append("w.user_id = ?")
        params.append(user_id)
    out: dict[str, int] = {}
    for r in conn.execute(
            "SELECT COALESCE(m.guid, w.guid) AS guid, COALESCE(w.last_viewed_at, 0) AS t FROM plex_watched w "
            f"LEFT JOIN media_items m ON m.rating_key = w.rating_key WHERE {' AND '.join(where)}", params):
        if r["guid"]:
            out[r["guid"]] = max(out.get(r["guid"], 0), r["t"])
    return out


def item_flags(conn: sqlite3.Connection, rating_keys: list[int]) -> dict[int, dict]:
    """user id -> {guids, last_viewed}: which of these items Plex says each person has watched.
    Guids fall back to the rating key as text, the same way the item page counts plays."""
    if not rating_keys or not enabled(conn):
        return {}
    out: dict[int, dict] = {}
    for i in range(0, len(rating_keys), 500):
        chunk = rating_keys[i:i + 500]
        for r in conn.execute(
                "SELECT w.user_id, COALESCE(m.guid, w.guid, CAST(w.rating_key AS TEXT)) AS g, w.last_viewed_at "
                "FROM plex_watched w LEFT JOIN media_items m ON m.rating_key = w.rating_key "
                f"WHERE w.rating_key IN ({','.join('?' * len(chunk))})", chunk):
            f = out.setdefault(r["user_id"], {"guids": set(), "last_viewed": 0})
            f["guids"].add(r["g"])
            f["last_viewed"] = max(f["last_viewed"], r["last_viewed_at"] or 0)
    return out
