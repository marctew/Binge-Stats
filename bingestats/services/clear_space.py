"""Find space and clearing it (docs/specs/clear-space.md sections 5 and 6).

find_space() turns the panel's controls into a list of shows (or a show's older seasons) to delete, sorted and cut
at the target. Nothing here writes to Sonarr or Box Office: queue() records a `clear_space` job and a `clearances`
row per item, and the worker sends them to Box Office (worker/boxoffice.py), which does the deleting.
"""
from __future__ import annotations

import json
import sqlite3
import time

from . import insights, jobs

MONTH_S = insights.MONTH_S
TB = 1024 ** 4               # the units every size in Binge is shown in (filters.filesize)
GB = 1024 ** 3
PAGE = 100
AFTER_TARGET = 20
SORTS = {"oldest": "Oldest last watched", "biggest": "Biggest", "least": "Least watched (share)",
         "cost": "Worst GB per hour"}
THENS = {"keep_following": "Keep following", "not_wanted": "Not wanted"}
DEFAULTS = {"target_tb": 2.0, "months": 12, "min_gb": 100, "status": ["ended"], "mode": "show", "keep_latest": 1,
            "skip_new_episode": True, "new_episode_months": 12, "skip_pinned": True, "skip_requested": True,
            "requested_months": 6, "skip_watched_by": [], "sort": "oldest", "default_then": "auto"}
CONTROLS = list(DEFAULTS)


class Refused(ValueError):
    """A sentence for the page."""


# -- the controls ----------------------------------------------------------------------------

def _num(v, default, lo, hi, cast=int):
    try:
        v = cast(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def parse(source) -> dict:
    """The panel's controls from a form (or a saved rule set's dict), with anything missing at its default.
    A form sends checkboxes only when ticked, so it carries `form=1` to tell "off" from "not sent"."""
    is_form = hasattr(source, "getlist")
    get = source.get
    many = (lambda k: source.getlist(k)) if is_form else (lambda k: source.get(k) or [])
    from_form = is_form and get("form") == "1"

    def flag(k):
        if from_form:
            return get(k) in ("1", "on", "true")
        v = get(k)
        return DEFAULTS[k] if v is None else bool(v) and v not in ("0", "false", "off")
    p = {
        "target_tb": _num(get("target_tb"), DEFAULTS["target_tb"], 0, 1000, float),
        "months": _num(get("months"), DEFAULTS["months"], 1, 120),
        "min_gb": _num(get("min_gb"), DEFAULTS["min_gb"], 0, 100000),
        "status": [s for s in many("status") if s in ("ended", "continuing")] if (from_form or get("status") is not None)
        else list(DEFAULTS["status"]),
        "mode": get("mode") if get("mode") in ("show", "seasons") else DEFAULTS["mode"],
        "keep_latest": _num(get("keep_latest"), DEFAULTS["keep_latest"], 1, 50),
        "skip_new_episode": flag("skip_new_episode"),
        "new_episode_months": _num(get("new_episode_months"), None, 1, 120),
        "skip_pinned": flag("skip_pinned"),
        "skip_requested": flag("skip_requested"),
        "requested_months": _num(get("requested_months"), DEFAULTS["requested_months"], 1, 120),
        "skip_watched_by": sorted({int(u) for u in many("skip_watched_by") if str(u).isdigit()}),
        "sort": get("sort") if get("sort") in SORTS else DEFAULTS["sort"],
        "default_then": get("default_then") if get("default_then") in ("auto", *THENS) else "auto",
    }
    if p["new_episode_months"] is None:            # follows "unwatched for" unless set
        p["new_episode_months"] = p["months"]
    return p


def then_for(row: dict, p: dict) -> str:
    if p["default_then"] in THENS:
        return p["default_then"]
    return "not_wanted" if p["mode"] == "show" and row["ended"] else "keep_following"


# -- the list --------------------------------------------------------------------------------

def _season_label(nums: list[int]) -> str:
    runs, start = [], None
    for i, n in enumerate(nums):
        if start is None:
            start = n
        if i == len(nums) - 1 or nums[i + 1] != n + 1:
            runs.append(f"S{start}" if start == n else f"S{start}–{n}")
            start = None
    return ", ".join(runs)


def signature(row: dict) -> str:
    """What Marc saw for a row: its size and seasons. Deleting checks it again, so a list that changed in the
    meantime (a library sync, a play) isn't deleted from blind."""
    return f"{row['rating_key']}:{row['size_bytes']}:{','.join(str(s['season']) for s in row['seasons'])}"


def _requested_recently(conn, since: float) -> tuple[set, set]:
    tvdb, tmdb = set(), set()
    for r in conn.execute("SELECT tvdb_id, tmdb_id FROM boxoffice_requests WHERE kind = 'tv' AND created_at >= ?",
                          (int(since),)):
        if r["tvdb_id"]:
            tvdb.add(r["tvdb_id"])
        if r["tmdb_id"]:
            tmdb.add(r["tmdb_id"])
    return tvdb, tmdb


def candidates(conn: sqlite3.Connection, p: dict, now: float, health: dict | None = None) -> list[dict]:
    """Every show (or set of older seasons) that matches the controls, sorted, before the target."""
    health = health or insights.library_health(conn, kind="show", now=now)
    window = now - p["months"] * MONTH_S
    new_ep = now - p["new_episode_months"] * MONTH_S
    pinned = {r[0] for r in conn.execute("SELECT DISTINCT tvdb_id FROM pins")} if p["skip_pinned"] else set()
    req_tvdb, req_tmdb = _requested_recently(conn, now - p["requested_months"] * MONTH_S) \
        if p["skip_requested"] and health["boxoffice"] else (set(), set())
    busy = {r[0] for r in conn.execute("SELECT rating_key FROM clearances WHERE status = 'queued'")}
    busy |= protected_keys(conn)
    watchers = set(p["skip_watched_by"])
    min_bytes = p["min_gb"] * GB
    out = []
    for s in health["rows"]:
        if s["type"] != "show" or s["rating_key"] in busy:
            continue
        if ("ended" if s["ended"] else "continuing") not in p["status"]:
            continue
        if p["skip_new_episode"] and (s["last_aired_at"] or 0) >= new_ep:
            continue
        if s.get("tvdb_id") in pinned:
            continue
        if s.get("tvdb_id") in req_tvdb or s.get("tmdb_id") in req_tmdb:
            continue
        if watchers and any(t >= window for u, t in s["watchers"].items() if u in watchers):
            continue
        if p["mode"] == "show":
            if (s["last_played"] or 0) >= window or (s["arrived_at"] or 0) >= window:
                continue
            seasons = list(s["seasons"].values())
            size = s["size_bytes"] or 0
            last_watched = s["last_played"]
        else:
            numbered = sorted(n for n in s["seasons"] if n > 0)
            older = numbered[:-p["keep_latest"]] if len(numbered) > p["keep_latest"] else []
            seasons = [s["seasons"][n] for n in older
                       if (s["seasons"][n]["last_watched_at"] or 0) < window
                       and (s["seasons"][n]["last_aired_at"] or 0) < window]
            if not seasons:
                continue
            size = sum(se["size_bytes"] for se in seasons)
            last_watched = max((se["last_watched_at"] or 0 for se in seasons), default=0) or None
        if size < min_bytes or size <= 0:
            continue
        row = {"rating_key": s["rating_key"], "tvdb_id": s.get("tvdb_id"), "title": s["title"], "year": s["year"],
               "thumb": s["thumb"], "library_name": s["library_name"], "size_bytes": size, "ended": s["ended"],
               "status": s["status"], "sonarr_id": s["sonarr_id"], "scope": p["mode"], "last_watched_at": last_watched,
               "last_user": s["last_user"] if p["mode"] == "show" else None, "share_watched": s["share_watched"],
               "gb_per_hour": s["gb_per_hour"], "requested_by": s.get("requested_by"),
               "requested_on": s.get("requested_on"), "episodes": s["episodes"],
               "seasons": [{"season": se["season"], "episode_files": se["episode_files"],
                            "bytes": se["files_bytes"], "size_bytes": se["size_bytes"]} for se in seasons]}
        row["season_label"] = _season_label([se["season"] for se in row["seasons"] if se["season"] > 0]) \
            if p["mode"] == "seasons" else None
        row["tickable"] = bool(row["sonarr_id"] and row["tvdb_id"])
        row["why_not"] = None if row["tickable"] else "Not matched to Sonarr, so Box Office can't delete it."
        row["then"] = then_for(row, p)
        row["sig"] = signature(row)
        out.append(row)
    key = {
        "oldest": lambda r: (r["last_watched_at"] or 0, -r["size_bytes"]),
        "biggest": lambda r: -r["size_bytes"],
        "least": lambda r: (r["share_watched"], -r["size_bytes"]),
        "cost": lambda r: (r["gb_per_hour"] is not None, -(r["gb_per_hour"] or 0), -r["size_bytes"]),
    }[p["sort"]]
    out.sort(key=key)
    return out


def find_space(conn: sqlite3.Connection, p: dict, now: float | None = None, *, unticked=(), chosen: dict | None = None,
               thens: dict | None = None, page: int = 1) -> dict:
    """The panel's list. With a target: the ticked rows first, then a "target reached" line, then up to 20 more
    to swap in, unticked. `chosen` is rating key -> True/False for rows Marc ticked or unticked himself. The rows
    he ticked count first; the rest are filled from the untouched rows, in sort order, until the total reaches
    the target. So ticking a row from below the line moves it up and swaps out what's no longer needed, and
    unticking one moves it down and pulls the next one in. With no target, everything that matches (less what he
    unticked), a page at a time."""
    now = now or time.time()
    rows = candidates(conn, p, now)
    chosen = {int(k): bool(v) for k, v in (chosen or {}).items() if str(k).isdigit()}
    chosen.update({int(k): False for k in unticked if str(k).isdigit()})
    thens = thens or {}
    target = int(p["target_tb"] * TB)
    for r in rows:
        r["chosen"] = chosen.get(r["rating_key"]) if r["tickable"] else None
        if thens.get(r["rating_key"]) in THENS:
            r["then"] = thens[r["rating_key"]]
    total = sum(r["size_bytes"] for r in rows if r["chosen"])
    for r in rows:
        if r["chosen"] is not None:
            r["ticked"] = r["chosen"]
        else:
            r["ticked"] = r["tickable"] and (not target or total < target)
            if r["ticked"]:
                total += r["size_bytes"]
    ticked = [r for r in rows if r["ticked"]]
    pages = 1
    line_after = None
    if target:
        rest = [r for r in rows if not r["ticked"]]
        reached = total >= target
        if reached:
            line_after = len(ticked) - 1
        visible = ticked + rest[:AFTER_TARGET] if reached else ticked + rest
    else:
        pages = max(1, -(-len(rows) // PAGE))
        page = max(1, min(page, pages))
        visible = rows[(page - 1) * PAGE: page * PAGE]
    return {"params": p, "rows": visible, "line_after": line_after, "reached": line_after is not None,
            "target_bytes": target, "total_bytes": total, "count": len(ticked), "matches": len(rows),
            "page": page, "pages": pages,
            "by_then": {t: {"count": sum(1 for r in ticked if r["then"] == t),
                            "bytes": sum(r["size_bytes"] for r in ticked if r["then"] == t)} for t in THENS},
            "ticked": ticked}


# -- protected shows ---------------------------------------------------------------------------
# Saved against the show, not a rule set: a protected show never appears in Find space, whatever the rules.

def protected_keys(conn: sqlite3.Connection) -> set[int]:
    return {r[0] for r in conn.execute("SELECT rating_key FROM space_protected")}


def protected(conn: sqlite3.Connection) -> list[dict]:
    """Protected shows, by title, with their poster and size when the library still has them."""
    rows = conn.execute(
        "SELECT p.rating_key, COALESCE(m.title, p.title) AS title, COALESCE(m.year, p.year) AS year, m.thumb, "
        "COALESCE(m.is_present, 0) AS is_present, p.created_at, "
        "(SELECT SUM(e.size_bytes) FROM media_items e WHERE e.grandparent_rating_key = p.rating_key "
        " AND e.type = 'episode' AND e.is_present = 1) AS size_bytes "
        "FROM space_protected p LEFT JOIN media_items m ON m.rating_key = p.rating_key "
        "ORDER BY title COLLATE NOCASE").fetchall()
    return [dict(r) for r in rows]


def protect(conn: sqlite3.Connection, rating_key: int, now: float | None = None) -> None:
    """Protect a show (web process)."""
    m = conn.execute("SELECT rating_key, tvdb_id, title, year FROM media_items WHERE rating_key = ? AND type = 'show'",
                     (rating_key,)).fetchone()
    if m is None:
        raise Refused("That show isn't in the library.")
    conn.execute("INSERT OR IGNORE INTO space_protected (rating_key, tvdb_id, title, year, created_at) "
                 "VALUES (?, ?, ?, ?, ?)", (m["rating_key"], m["tvdb_id"], m["title"], m["year"],
                                            int(now or time.time())))


def unprotect(conn: sqlite3.Connection, rating_key: int) -> None:
    conn.execute("DELETE FROM space_protected WHERE rating_key = ?", (rating_key,))


# -- rule sets -------------------------------------------------------------------------------

def rule_sets(conn: sqlite3.Connection) -> list[dict]:
    return [{"id": r["id"], "name": r["name"], "params": parse(json.loads(r["params"]))}
            for r in conn.execute("SELECT * FROM space_rules ORDER BY name")]


def rule_set(conn: sqlite3.Connection, rule_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM space_rules WHERE id = ?", (rule_id,)).fetchone()
    return {"id": r["id"], "name": r["name"], "params": parse(json.loads(r["params"]))} if r else None


def save_rule_set(conn: sqlite3.Connection, name: str, p: dict, now: float | None = None) -> int:
    """Save the controls under a name (replacing a rule set of that name). Web process."""
    name = " ".join((name or "").split())[:60]
    if not name:
        raise Refused("Give the rule set a name.")
    now = int(now or time.time())
    conn.execute("INSERT INTO space_rules (name, params, created_at, updated_at) VALUES (?, ?, ?, ?) "
                 "ON CONFLICT(name) DO UPDATE SET params = excluded.params, updated_at = excluded.updated_at",
                 (name, json.dumps(p), now, now))
    return conn.execute("SELECT id FROM space_rules WHERE name = ?", (name,)).fetchone()[0]


def delete_rule_set(conn: sqlite3.Connection, rule_id: int) -> None:
    conn.execute("DELETE FROM space_rules WHERE id = ?", (rule_id,))


# -- deleting --------------------------------------------------------------------------------

def queue(conn: sqlite3.Connection, p: dict, picks: dict[int, str], sigs: dict[int, str], *, reason: str,
          now: float | None = None) -> int:
    """Record a deletion: a `clear_space` job and a queued `clearances` row per show. `picks` is rating key ->
    keep_following | not_wanted, for the rows Marc confirmed; `sigs` what each looked like when he did. Web process:
    nothing is sent from here."""
    now = now or time.time()
    if not insights.boxoffice_on(conn):
        raise Refused("Box Office isn't connected: add it in Settings → Sonarr, Radarr and SABnzbd.")
    if not picks:
        raise Refused("Nothing ticked to delete.")
    rows = {r["rating_key"]: r for r in candidates(conn, p, now)}
    items = []
    for rk, then in picks.items():
        r = rows.get(rk)
        if r is None or not r["tickable"] or then not in THENS:
            raise Refused("The list has changed since it was shown (a sync or a play). Review it again.")
        if sigs.get(rk) != r["sig"]:
            raise Refused(f"{r['title']} has changed since the list was shown. Review it again.")
        items.append((r, then))
    try:
        job_id = jobs.create(conn, "clear_space", {"reason": reason[:120], "items": len(items),
                                                    "bytes": sum(r["size_bytes"] for r, _t in items)}, now=now)
    except jobs.JobBusy:
        raise Refused("A deletion is already running. Wait for it to finish.") from None
    for r, then in items:
        conn.execute("INSERT INTO clearances (job_id, rating_key, tvdb_id, title, scope, seasons, then_, "
                     "expected_bytes, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?)",
                     (job_id, r["rating_key"], r["tvdb_id"],
                      r["title"] + (f" ({r['year']})" if r["year"] else ""), r["scope"],
                      json.dumps([{"season": s["season"], "episode_files": s["episode_files"], "bytes": s["bytes"]}
                                  for s in r["seasons"]]) if r["scope"] == "seasons" else None,
                      then, r["size_bytes"], int(now)))
    return job_id


def boxoffice_items(conn: sqlite3.Connection, job_id: int) -> list[dict]:
    """The clear_space body's items for a job, in clearances order (worker)."""
    out = []
    for c in conn.execute("SELECT * FROM clearances WHERE job_id = ? ORDER BY id", (job_id,)):
        item = {"kind": "tv", "tvdb_id": c["tvdb_id"], "title": c["title"], "scope": c["scope"], "then": c["then_"],
                "expected_bytes": c["expected_bytes"], "_id": c["id"]}
        if c["scope"] == "seasons":
            item["seasons"] = json.loads(c["seasons"] or "[]")
        out.append(item)
    return out


def cleared(conn: sqlite3.Connection, limit: int | None = None) -> list[dict]:
    """The Cleared tab: every deletion, newest first."""
    rows = []
    for c in conn.execute("SELECT * FROM clearances ORDER BY created_at DESC, id DESC" +
                          (f" LIMIT {int(limit)}" if limit else "")):
        r = dict(c)
        seasons = json.loads(r["seasons"] or "[]")
        r["season_label"] = _season_label([s["season"] for s in seasons]) if r["scope"] == "seasons" else "Whole show"
        r["then_label"] = THENS[r["then_"]]
        rows.append(r)
    return rows


def cleared_csv(rows: list[dict], tz) -> str:
    import csv
    import io
    from datetime import datetime
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["date", "title", "seasons", "size_gb", "freed_gb", "choice", "result", "message", "batch_url"])
    for r in rows:
        w.writerow([datetime.fromtimestamp(r["created_at"], tz).strftime("%Y-%m-%d %H:%M"), r["title"],
                    r["season_label"], round((r["expected_bytes"] or 0) / GB, 2),
                    "" if r["freed_bytes"] is None else round(r["freed_bytes"] / GB, 2), r["then_label"],
                    r["status"], r["message"] or "", r["batch_url"] or ""])
    return out.getvalue()
