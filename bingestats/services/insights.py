"""Transcode insights and library health (SPEC.md section 12)."""
from __future__ import annotations

import csv
import io
import json
import sqlite3
import time
from collections import Counter, defaultdict

from ..transcode import FILE_REASONS, REASON_LABELS
from . import headroom, settings, stats, watched
from .binges import show_guids, show_key

# -- transcodes --------------------------------------------------------------------------

BY_FIELDS = {
    "user": "Person",
    "product": "App",
    "player": "Device",
    "src_video_codec": "Source video codec",
    "src_audio_codec": "Source audio codec",
    "src_resolution": "Source resolution",
}
CANDIDATE_MIN_PLAYS = 3
CANDIDATE_MIN_SHARE = 0.5


def _heads(conn: sqlite3.Connection, rng: stats.Range | None, extra_where: str = "", params=()) -> list:
    """One row per play (resumed parts folded into their first part)."""
    where = ["p.group_id IS NULL"]
    args: list = []
    if rng is not None:
        where += ["p.started_at >= ?", "p.started_at < ?"]
        args += [rng.start, rng.end]
    if extra_where:
        where.append(extra_where)
        args += list(params)
    return conn.execute(
        "SELECT p.id, p.user_id, p.guid, p.rating_key, p.media_type, p.title, p.grandparent_title, p.year, "
        "p.season_index, p.episode_index, p.thumb, p.decision, p.transcode_reasons, p.product, p.player_title, "
        "p.src_video_codec, p.src_audio_codec, p.src_audio_channels, p.src_resolution, p.src_container, "
        "p.src_dynamic_range, p.started_at, COALESCE(u.friendly_name, u.username) AS user_name "
        f"FROM plays p LEFT JOIN users u ON u.id = p.user_id WHERE {' AND '.join(where)}", args).fetchall()


def _reasons(row) -> list[str]:
    try:
        return list(json.loads(row["transcode_reasons"] or "[]"))
    except (TypeError, ValueError):
        return []


def decision_share(conn: sqlite3.Connection, rng: stats.Range) -> dict:
    """Share of plays by decision per period, as percentages (stacked to 100)."""
    ts = stats.timeseries(conn, rng, metric="plays", split="decision")
    totals = [sum(col) for col in zip(*(s["data"] for s in ts["series"]))] if ts["series"] else []
    for s in ts["series"]:
        s["data"] = [round(v / t * 100, 1) if t else 0 for v, t in zip(s["data"], totals)]
    order = {"Direct Play": 0, "Direct Stream": 1, "Transcode": 2}
    ts["series"].sort(key=lambda s: order.get(s["name"], 9))
    ts["counts"] = totals
    return ts


def reasons(conn: sqlite3.Connection, rng: stats.Range) -> dict:
    """Why things transcoded, ranked. A play can have several reasons."""
    c: Counter = Counter()
    for r in _heads(conn, rng, "p.decision = 'transcode'"):
        rs = _reasons(r)
        for code in rs or ["unknown"]:
            c[REASON_LABELS.get(code, "Not recorded" if code == "unknown" else code)] += 1
    return {"items": [{"name": n, "value": v} for n, v in c.most_common()]}


def _label(field: str, row) -> str:
    if field == "user":
        return row["user_name"] or str(row["user_id"])
    if field == "player":
        return row["player_title"] or "Unknown"
    if field == "src_resolution":
        return stats._res_label(row["src_resolution"])
    v = row[field]
    return (str(v).upper() if field != "product" else str(v)) if v else "Unknown"


def transcode_by(conn: sqlite3.Connection, rng: stats.Range, field: str, limit: int = 8) -> list[dict]:
    """For each person / app / codec: plays, transcodes and the transcoded share."""
    field = field if field in BY_FIELDS else "user"
    plays: Counter = Counter()
    trans: Counter = Counter()
    for r in _heads(conn, rng):
        name = _label(field, r)
        plays[name] += 1
        if r["decision"] == "transcode":
            trans[name] += 1
    rows = [{"name": n, "plays": plays[n], "transcodes": trans[n],
             "pct": round(trans[n] / plays[n] * 100) if plays[n] else 0} for n in plays]
    rows.sort(key=lambda x: (-x["transcodes"], -x["pct"], -x["plays"]))
    return [r for r in rows if r["transcodes"]][:limit]


def _display(row) -> str:
    if row["media_type"] == "episode" and row["grandparent_title"]:
        se = ""
        if row["season_index"] is not None and row["episode_index"] is not None:
            se = f" S{row['season_index']:02d}E{row['episode_index']:02d}"
        return f"{row['grandparent_title']}{se}"
    return f"{row['title']} ({row['year']})" if row["year"] else (row["title"] or "Unknown")


def reencode_candidates(conn: sqlite3.Connection, rng: stats.Range | None = None, limit: int = 50) -> list[dict]:
    """Files that keep transcoding because of the file itself (codec, HDR,
    subtitles, container): >= 3 plays and >= half of them transcoded for one
    of those reasons. Ranked by transcoded plays."""
    acc: dict[str, dict] = {}
    for r in _heads(conn, rng, "p.media_type IN ('movie', 'episode') AND p.guid IS NOT NULL"):
        a = acc.setdefault(r["guid"], {"guid": r["guid"], "plays": 0, "file_transcodes": 0, "reasons": Counter(),
                                       "people": set(), "last": r})
        a["plays"] += 1
        a["people"].add(r["user_id"])
        if r["started_at"] >= a["last"]["started_at"]:
            a["last"] = r
        file_reasons = [x for x in _reasons(r) if x in FILE_REASONS] if r["decision"] == "transcode" else []
        if file_reasons:
            a["file_transcodes"] += 1
            a["reasons"].update(file_reasons)
    picked = [a for a in acc.values()
              if a["plays"] >= CANDIDATE_MIN_PLAYS and a["file_transcodes"] / a["plays"] >= CANDIDATE_MIN_SHARE]
    picked.sort(key=lambda a: (-a["file_transcodes"], -a["plays"]))
    picked = picked[:limit]
    files = {}
    if picked:
        g = [a["guid"] for a in picked]
        for m in conn.execute(
                "SELECT guid, rating_key, video_codec, video_resolution, video_dynamic_range, audio_codec, "
                "audio_channels, container, size_bytes, thumb, grandparent_rating_key, file_path FROM media_items "
                f"WHERE is_present = 1 AND guid IN ({','.join('?' * len(g))})", g):
            files[m["guid"]] = m
    out = []
    done = headroom.Conversions(conn)
    for a in picked:
        last, m = a["last"], files.get(a["guid"])
        out.append({
            "headroom_q": headroom.search_for(m["file_path"]) if m else None,
            "saved": done.saved(m["file_path"]) if m else None,      # bytes, if HeadRoom has converted it since
            "title": _display(last), "media_type": last["media_type"], "guid": a["guid"],
            "rating_key": m["rating_key"] if m else None, "thumb": (m["thumb"] if m else None) or last["thumb"],
            "plays": a["plays"], "file_transcodes": a["file_transcodes"], "people": len(a["people"]),
            "pct": round(a["file_transcodes"] / a["plays"] * 100),
            "reasons": [REASON_LABELS.get(k, k) for k, _n in a["reasons"].most_common()],
            "video_codec": (m["video_codec"] if m else None) or last["src_video_codec"],
            "resolution": (m["video_resolution"] if m else None) or last["src_resolution"],
            "dynamic_range": (m["video_dynamic_range"] if m else None) or last["src_dynamic_range"],
            "audio_codec": (m["audio_codec"] if m else None) or last["src_audio_codec"],
            "audio_channels": (m["audio_channels"] if m else None) or last["src_audio_channels"],
            "container": (m["container"] if m else None) or last["src_container"],
            "size_bytes": m["size_bytes"] if m else None, "in_library": m is not None,
        })
    return out


def transcode_summary(conn: sqlite3.Connection, rng: stats.Range) -> dict:
    heads = _heads(conn, rng)
    t = [r for r in heads if r["decision"] == "transcode"]
    file_t = [r for r in t if any(x in FILE_REASONS for x in _reasons(r))]
    return {"plays": len(heads), "transcodes": len(t),
            "pct": round(len(t) / len(heads) * 100) if heads else 0,
            "file_transcodes": len(file_t),
            "file_pct": round(len(file_t) / len(t) * 100) if t else 0,
            "people": len({r["user_id"] for r in t})}


# -- library health ----------------------------------------------------------------------
# Shows (docs/specs/clear-space.md section 3): a show dates from when it arrived (Sonarr's added date, else its
# oldest episode), never from its newest file, because Plex resets added_at whenever a file is replaced. It stays
# fresh while new episodes air (Plex's air dates, or Sonarr's last airing) or anyone watches it.

TABS = {"stale": "Stale", "never": "Never watched", "barely": "Barely watched", "cost": "GB per hour watched",
        "cleared": "Cleared"}
NEVER_DAYS = 90
MONTH_S = 30.44 * 86400
_EPOCH_DAY = {}


def _air_ts(value: str | None) -> int | None:
    """A YYYY-MM-DD air date as midnight UTC."""
    if not value:
        return None
    v = value[:10]
    if v not in _EPOCH_DAY:
        import calendar
        try:
            y, m, d = (int(x) for x in v.split("-"))
            _EPOCH_DAY[v] = calendar.timegm((y, m, d, 0, 0, 0))
        except ValueError:
            _EPOCH_DAY[v] = None
    return _EPOCH_DAY[v]


def _items(conn: sqlite3.Connection, library_id: int | None, kind: str | None) -> list[dict]:
    where = ["m.is_present = 1", "m.type IN ('movie', 'show')"]
    params: list = []
    if library_id is not None:
        where.append("m.library_id = ?")
        params.append(library_id)
    if kind in ("movie", "show"):
        where.append("m.type = ?")
        params.append(kind)
    return [dict(r) for r in conn.execute(
        "SELECT m.rating_key, m.guid, m.type, m.title, m.year, m.thumb, m.added_at, m.size_bytes, m.library_id, "
        "m.tvdb_id, m.tmdb_id, m.synced_at, l.name AS library_name FROM media_items m "
        "LEFT JOIN libraries l ON l.id = m.library_id "
        f"WHERE {' AND '.join(where)}", params)]


def _play_stats(conn: sqlite3.Connection) -> tuple[dict, dict]:
    """Per movie guid and per show key: plays, hours, last played and by whom."""
    guids = show_guids(conn)
    movies: dict[str, dict] = defaultdict(lambda: {"plays": 0, "play_s": 0, "last_played": None, "last_user": None})
    shows: dict[str, dict] = defaultdict(lambda: {"plays": 0, "play_s": 0, "last_played": None, "last_user": None})
    for r in conn.execute(
            "SELECT p.media_type, p.guid, p.grandparent_guid, p.grandparent_rating_key, p.grandparent_title, "
            "p.group_id, p.play_s, p.started_at, COALESCE(u.friendly_name, u.username) AS user_name "
            "FROM plays p LEFT JOIN users u ON u.id = p.user_id WHERE p.media_type IN ('movie', 'episode') "
            "ORDER BY p.started_at"):
        if r["media_type"] == "movie":
            key, bucket = r["guid"], movies
        else:
            key, bucket = show_key(r, guids), shows
        if not key:
            continue
        s = bucket[key]
        s["plays"] += 1 if r["group_id"] is None else 0
        s["play_s"] += r["play_s"] or 0
        s["last_played"], s["last_user"] = r["started_at"], r["user_name"]
    # Plex's own flags: watched, so not "never watched", and their time counts for "stale"; not plays or hours.
    flags = [("movie", g, t) for g, t in watched.movies(conn).items()]
    flags += [("episode", show_key(r, guids), r["started_at"]) for r in watched.episodes(conn)]
    for kind, key, t in flags:
        if not key:
            continue
        s = (movies if kind == "movie" else shows)[key]
        s["flagged"] = True
        if t and t > (s["last_played"] or 0):
            s["last_played"] = t
    return movies, shows


def cleared_map(conn: sqlite3.Connection) -> dict[int, dict]:
    """Show rating key -> {"show": cleared_at} or {season: cleared_at}: what Find space deleted. An item counts as
    gone until a library sync after the deletion still finds it present."""
    out: dict[int, dict] = {}
    for r in conn.execute("SELECT rating_key, scope, seasons, cleared_at FROM clearances "
                          "WHERE status = 'done' AND rating_key IS NOT NULL"):
        d = out.setdefault(r["rating_key"], {})
        if r["scope"] == "show":
            d["show"] = max(d.get("show", 0), r["cleared_at"] or 0)
        else:
            for se in json.loads(r["seasons"] or "[]"):
                n = se["season"] if isinstance(se, dict) else se
                d[n] = max(d.get(n, 0), r["cleared_at"] or 0)
    return out


def _episode_watches(conn: sqlite3.Connection) -> tuple[dict, dict, dict]:
    """From plays and Plex flags: per episode id (guid, else rk:<key>) {user: last}; per (show key, season)
    the latest time; per show key {user: last}."""
    guids = show_guids(conn)
    eps: dict[str, dict] = defaultdict(dict)
    seasons: dict[tuple, int] = {}
    people: dict[str, dict] = defaultdict(dict)

    def add(ep_id, show, season, user, t):
        t = t or 0
        if ep_id:
            eps[ep_id][user] = max(eps[ep_id].get(user, 0), t)
        if show:
            if season is not None:
                seasons[(show, season)] = max(seasons.get((show, season), 0), t)
            people[show][user] = max(people[show].get(user, 0), t)
    for r in conn.execute("SELECT user_id, guid, rating_key, started_at, grandparent_guid, grandparent_rating_key, "
                          "grandparent_title, season_index FROM plays WHERE media_type = 'episode'"):
        ep = r["guid"] or (f"rk:{r['rating_key']}" if r["rating_key"] else None)
        add(ep, show_key(r, guids), r["season_index"], r["user_id"], r["started_at"])
    for r in watched.episodes(conn):
        ep = r["guid"] or f"rk:{r['rating_key']}"
        add(ep, show_key(r, guids), r["season_index"], r["user_id"], r["started_at"])
    return eps, seasons, people


def _requests(conn: sqlite3.Connection) -> tuple[dict, dict]:
    """Box Office requests: earliest per tvdb id and per tmdb id."""
    by_tvdb, by_tmdb = {}, {}
    for r in conn.execute("SELECT * FROM boxoffice_requests ORDER BY created_at, id"):
        r = dict(r)
        if r["tvdb_id"] and r["tvdb_id"] not in by_tvdb and r["kind"] == "tv":
            by_tvdb[r["tvdb_id"]] = r
        if r["tmdb_id"] and (r["kind"], r["tmdb_id"]) not in by_tmdb:
            by_tmdb[(r["kind"], r["tmdb_id"])] = r
    return by_tvdb, by_tmdb


def boxoffice_on(conn: sqlite3.Connection) -> bool:
    return bool(settings.get(conn, "boxoffice.url") and settings.get(conn, "boxoffice.token"))


def _show_figures(conn: sqlite3.Connection, shows: list[dict], window_start: float) -> None:
    """Fill in each show's arrival, airing, size, seasons and how much was watched in the window (in place)."""
    if not shows:
        return
    sonarr = {r["tvdb_id"]: dict(r) for r in conn.execute(
        "SELECT id, tvdb_id, status, ended, added_at, previous_airing FROM sonarr_series WHERE tvdb_id IS NOT NULL")}
    cleared = cleared_map(conn)
    eps_by_show: dict[int, list] = defaultdict(list)
    for e in conn.execute("SELECT rating_key, guid, grandparent_rating_key, parent_rating_key, season_index, "
                          "size_bytes, added_at, originally_available_at, synced_at FROM media_items "
                          "WHERE type = 'episode' AND is_present = 1"):
        eps_by_show[e["grandparent_rating_key"]].append(e)
    ep_watch, season_watch, show_people = _episode_watches(conn)
    for s in shows:
        rk = s["rating_key"]
        key = s["guid"] or f"rk:{rk}"
        gone = cleared.get(rk, {})
        son = sonarr.get(s.get("tvdb_id")) if s.get("tvdb_id") else None
        size = touched = 0
        n = skipped = 0
        first_added = last_air = None
        seasons: dict[int, dict] = {}
        for e in eps_by_show.get(rk, []):
            sn = e["season_index"] if e["season_index"] is not None else 0
            t_gone = gone.get("show") or gone.get(sn)
            if t_gone and t_gone > (e["synced_at"] or 0):
                skipped += 1
                continue                              # deleted by Find space, not seen again since
            esize = e["size_bytes"] or 0
            size += esize
            n += 1
            if e["added_at"]:
                first_added = e["added_at"] if first_added is None else min(first_added, e["added_at"])
            air = _air_ts(e["originally_available_at"])
            if air:
                last_air = air if last_air is None else max(last_air, air)
            who = ep_watch.get(e["guid"] or f"rk:{e['rating_key']}") or ep_watch.get(f"rk:{e['rating_key']}") or {}
            if who and max(who.values()) >= window_start:
                touched += esize
            se = seasons.setdefault(sn, {"season": sn, "rating_key": e["parent_rating_key"], "size_bytes": 0,
                                         "episodes": 0, "file_sizes": set(), "last_aired_at": None,
                                         "episode_ids": []})
            se["size_bytes"] += esize
            se["episodes"] += 1
            se["file_sizes"].add(esize)
            se["episode_ids"].append(e["guid"] or f"rk:{e['rating_key']}")
            if air:
                se["last_aired_at"] = air if se["last_aired_at"] is None else max(se["last_aired_at"], air)
        for sn, se in seasons.items():
            # A file holding two episodes is two Plex episodes of the same size: counted once.
            se["episode_files"], se["files_bytes"] = len(se["file_sizes"]), sum(se["file_sizes"])
            del se["file_sizes"]
            se["last_watched_at"] = season_watch.get((key, sn))
        prev = son["previous_airing"] if son else None
        last_aired = max([t for t in (last_air, prev) if t] or [0]) or None
        s.update(size_bytes=size, episodes=n, seasons=dict(sorted(seasons.items())),
                 arrived_at=(son["added_at"] if son and son["added_at"] else None) or first_added or s["added_at"],
                 last_aired_at=last_aired, sonarr_id=son["id"] if son else None,
                 status=(son["status"] or ("ended" if son["ended"] else "continuing")) if son else None,
                 ended=(bool(son["ended"]) or son["status"] == "ended") if son else True,
                 bytes_touched=touched, share_watched=round(touched / size, 3) if size else 0.0,
                 watchers=show_people.get(key, {}), cleared_all=bool(skipped and not n))
        s["_episode_users"] = {eid: ep_watch.get(eid, {}) for se in seasons.values() for eid in se["episode_ids"]}


def _request_columns(conn: sqlite3.Connection, rows: list[dict], names: dict[int, str]) -> None:
    by_tvdb, by_tmdb = _requests(conn)
    for r in rows:
        req = None
        if r["type"] == "show":
            req = by_tvdb.get(r.get("tvdb_id")) or by_tmdb.get(("tv", r.get("tmdb_id")))
        else:
            req = by_tmdb.get(("film", r.get("tmdb_id")))
        r["requested_by"] = req["who"] if req else None
        r["requested_on"] = req["created_at"] if req else None
        r["requested_user"] = req["user_id"] if req else None
        r["requester_watched"] = None
        if not req or not req["user_id"]:
            continue
        uid = req["user_id"]
        if r["type"] == "show":
            eu = r.get("_episode_users") or {}
            seen = sum(1 for users in eu.values() if uid in users)
            share = seen / len(eu) if eu else 0
            r["requester_watched"] = "No" if not seen else ("Started" if share < 0.1 else f"{round(share * 100)}%")
        else:
            r["requester_watched"] = "Yes" if uid in r.get("watchers", {}) else "No"


def library_health(conn: sqlite3.Connection, *, library_id: int | None = None, kind: str | None = None,
                   now: float | None = None) -> dict:
    now = now or time.time()
    months = int(settings.get(conn, "library.stale_months"))
    cutoff = now - months * MONTH_S
    never_cutoff = now - NEVER_DAYS * 86400
    movies, shows = _play_stats(conn)
    items = _items(conn, library_id, kind)
    _show_figures(conn, [i for i in items if i["type"] == "show"], cutoff)
    film_people: dict[str, dict] = defaultdict(dict)
    if any(i["type"] == "movie" for i in items) and boxoffice_on(conn):
        for r in conn.execute("SELECT guid, user_id, MAX(started_at) t FROM plays WHERE media_type = 'movie' "
                              "GROUP BY guid, user_id"):
            film_people[r["guid"]][r["user_id"]] = r["t"]
    rows = []
    for i in items:
        s = (movies if i["type"] == "movie" else shows).get(i["guid"]) if i["guid"] else None
        if s is None and i["type"] == "show":
            s = shows.get(f"rk:{i['rating_key']}")
        s = s or {"plays": 0, "play_s": 0, "last_played": None, "last_user": None}
        if i.get("cleared_all"):
            continue                                   # deleted by Find space
        hours = s["play_s"] / 3600
        size_gb = (i["size_bytes"] or 0) / 1e9
        row = {**i, **s, "hours": round(hours, 1),
               "gb_per_hour": round(size_gb / hours, 1) if hours >= 0.05 else None}
        if i["type"] == "movie":
            row.update(arrived_at=i["added_at"], watchers=film_people.get(i["guid"], {}))
        rows.append(row)
    names = {r["id"]: r["name"] for r in conn.execute(
        "SELECT id, COALESCE(friendly_name, username) AS name FROM users")}
    if boxoffice_on(conn):
        _request_columns(conn, rows, names)
    arrived = lambda r: r.get("arrived_at") or r["added_at"] or 0  # noqa: E731

    def is_stale(r):
        if (r["last_played"] or 0) >= cutoff or arrived(r) >= cutoff:
            return False
        return r["type"] != "show" or (r.get("last_aired_at") or 0) < cutoff
    stale = [r for r in rows if is_stale(r)]
    never = [r for r in rows if arrived(r) < never_cutoff and not r["plays"] and not r.get("flagged")]
    share_min = float(settings.get(conn, "library.barely_share"))
    min_bytes = int(settings.get(conn, "library.barely_min_gb")) * 1e9
    barely = [r for r in rows if r["type"] == "show" and (r["last_played"] or 0) >= cutoff
              and r["share_watched"] < share_min and (r["size_bytes"] or 0) >= min_bytes]
    cost = [r for r in rows if r["size_bytes"]]
    by_size = lambda r: -(r["size_bytes"] or 0)  # noqa: E731
    stale.sort(key=by_size)
    never.sort(key=by_size)
    barely.sort(key=lambda r: -((r["size_bytes"] or 0) - r["bytes_touched"]))
    # no plays = infinite cost: those first (biggest first), then the worst ratio
    cost.sort(key=lambda r: (r["gb_per_hour"] is not None, -(r["gb_per_hour"] or 0), by_size(r)))
    return {
        "months": months, "never_days": NEVER_DAYS, "barely_share": share_min,
        "barely_min_gb": int(settings.get(conn, "library.barely_min_gb")), "boxoffice": boxoffice_on(conn),
        "stale": stale, "never": never, "barely": barely, "cost": cost, "rows": rows,
        "totals": {
            "stale_bytes": sum(r["size_bytes"] or 0 for r in stale), "stale_items": len(stale),
            "never_bytes": sum(r["size_bytes"] or 0 for r in never), "never_items": len(never),
            "barely_bytes": sum((r["size_bytes"] or 0) - r["bytes_touched"] for r in barely),
            "barely_items": len(barely),
            "item_count": len(rows), "bytes": sum(r["size_bytes"] or 0 for r in rows),
        },
    }


def health_csv(rows: list[dict], tz) -> str:
    from datetime import datetime
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["title", "year", "type", "library", "size_gb", "added", "plays", "hours_watched", "gb_per_hour",
                "last_played", "last_played_by", "last_aired", "share_watched_12m", "requested_by", "requested_on",
                "requester_watched"])
    fmt = lambda ts: datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d") if ts else ""  # noqa: E731
    for r in rows:
        w.writerow([r["title"], r["year"] or "", r["type"], r["library_name"] or "",
                    round((r["size_bytes"] or 0) / 1e9, 2), fmt(r.get("arrived_at") or r["added_at"]), r["plays"],
                    r["hours"], "" if r["gb_per_hour"] is None else r["gb_per_hour"], fmt(r["last_played"]),
                    r["last_user"] or "", fmt(r.get("last_aired_at")),
                    "" if r["type"] != "show" else r.get("share_watched", 0),
                    r.get("requested_by") or "", fmt(r.get("requested_on")), r.get("requester_watched") or ""])
    return out.getvalue()


def public_row(r: dict) -> dict:
    """A health row without the working parts (for JSON)."""
    out = {k: v for k, v in r.items() if not k.startswith("_") and k not in ("watchers",)}
    if "seasons" in out:
        out["seasons"] = [{k: v for k, v in se.items() if k != "episode_ids"} for se in out["seasons"].values()]
    return out
