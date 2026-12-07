"""Film lookup by spoken title (GET /api/v1/films/lookup, docs/specs/film-lookup.md).

"Have I seen Heat?" for one person: films in Plex, plus films that person (or anyone)
played that have since left Plex, matched like the show lookup. Watched is their
watched plays plus Plex's own watched flags (services/watched.py). With no user there's
no viewer block, never the owner's.
"""
from __future__ import annotations

import sqlite3

from .shows import LOOKUP_MAX, literal, normalise


def _candidates(conn: sqlite3.Connection) -> dict[str, dict]:
    """Films by guid (a film in two libraries is one film): title, year, rating keys in Plex."""
    out: dict[str, dict] = {}
    for r in conn.execute("SELECT m.rating_key, m.guid, m.title, m.year, l.name AS library FROM media_items m "
                          "LEFT JOIN libraries l ON l.id = m.library_id "
                          "WHERE m.type = 'movie' AND m.is_present = 1 ORDER BY m.rating_key"):
        key = r["guid"] or f"rk:{r['rating_key']}"
        f = out.setdefault(key, {"guid": r["guid"], "title": r["title"], "year": r["year"], "rating_keys": [],
                                 "libraries": []})
        f["rating_keys"].append(r["rating_key"])
        if r["library"] and r["library"] not in f["libraries"]:
            f["libraries"].append(r["library"])
    for r in conn.execute("SELECT guid, title, MAX(year) AS year FROM plays WHERE media_type = 'movie' "
                          "AND guid IS NOT NULL GROUP BY guid"):
        out.setdefault(r["guid"], {"guid": r["guid"], "title": r["title"], "year": r["year"], "rating_keys": [],
                                   "libraries": []})
    return out


def _viewer(conn: sqlite3.Connection, user_id: int, films: list[dict]) -> dict[str, dict]:
    """guid or rk:key -> this person's watched state, from plays and Plex's flags together."""
    from . import watched as watched_svc
    keys = {}
    for f in films:
        k = f["guid"] or f"rk:{f['rating_keys'][0]}"
        keys[k] = f
    by_rk = {rk: k for k, f in keys.items() for rk in f["rating_keys"]}
    out = {k: {"plays": [], "flag_views": 0, "flag_at": 0} for k in keys}
    for r in conn.execute("SELECT guid, rating_key, started_at, stopped_at, watched, percent_complete FROM plays "
                          "WHERE user_id = ? AND media_type = 'movie' ORDER BY started_at", (user_id,)):
        k = r["guid"] if r["guid"] in out else by_rk.get(r["rating_key"])
        if k in out:
            out[k]["plays"].append(r)
    if watched_svc.enabled(conn):
        for r in conn.execute("SELECT w.rating_key, COALESCE(m.guid, w.guid) AS guid, w.view_count, w.last_viewed_at "
                              "FROM plex_watched w LEFT JOIN media_items m ON m.rating_key = w.rating_key "
                              "WHERE w.user_id = ? AND w.media_type = 'movie'", (user_id,)):
            k = r["guid"] if r["guid"] in out else by_rk.get(r["rating_key"])
            if k in out:
                o = out[k]
                o["flag_views"] = max(o["flag_views"], r["view_count"] or 0)
                o["flag_at"] = max(o["flag_at"], r["last_viewed_at"] or 0)
    result = {}
    for k, o in out.items():
        done = [p for p in o["plays"] if p["watched"]]
        last_done = max([p["stopped_at"] for p in done] + [o["flag_at"]] + [0])
        latest = o["plays"][-1] if o["plays"] else None
        in_progress = bool(latest and not latest["watched"] and latest["started_at"] > last_done
                           and (latest["percent_complete"] or 0) > 0)
        result[k] = {
            "watched": bool(done) or o["flag_views"] > 0,
            "times_watched": max(len(done), o["flag_views"]),     # Plex's count includes plays Binge saw
            "last_watched_at": last_done or None,
            "marked_in_plex": o["flag_views"] > 0,
            "in_progress": in_progress,
            "progress_pct": latest["percent_complete"] if in_progress else None,
            "last_played_at": latest["started_at"] if latest else None,
        }
    return result


def lookup(conn: sqlite3.Connection, q: str, user_id: int | None, limit: int = 5) -> list[dict]:
    limit = max(1, min(int(limit or 5), LOOKUP_MAX))
    want = normalise(q)
    if not want:
        return []
    ranked = []
    for f in _candidates(conn).values():
        have = normalise(f["title"])
        if not have:
            continue
        rank = 0 if have == want else 1 if have.startswith(want) else 2 if want in have else None
        if rank is not None:
            ranked.append((rank, f))
    if not ranked:
        return []
    films = [f for _, f in ranked]
    seen = _viewer(conn, user_id, films) if user_id is not None else {}
    key = lambda f: f["guid"] or f"rk:{f['rating_keys'][0]}"  # noqa: E731
    said = literal(q)
    ranked.sort(key=lambda rf: (rf[0], literal(rf[1]["title"]) != said,          # "the heat" -> The Heat first
                                not rf[1]["rating_keys"],                          # in Plex before gone
                                -((seen.get(key(rf[1])) or {}).get("last_played_at") or
                                  (seen.get(key(rf[1])) or {}).get("last_watched_at") or 0),
                                (rf[1]["title"] or "").lower(), -(rf[1]["year"] or 0)))
    out = []
    for _, f in ranked[:limit]:
        out.append({"title": f["title"], "year": f["year"], "in_plex": bool(f["rating_keys"]),
                    "rating_key": f["rating_keys"][0] if f["rating_keys"] else None, "libraries": f["libraries"],
                    "viewer": seen.get(key(f)) if user_id is not None else None})
    return out
