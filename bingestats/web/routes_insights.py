"""Insights pages (SPEC.md sections 11 and 12): binges, transcodes, library health."""
from __future__ import annotations

from flask import Blueprint, Response, current_app, flash, make_response, redirect, render_template, request, url_for

from .. import du_web
from ..services import arr, binges, clear_space, collection, headroom, insights, playback, stats

bp = Blueprint("insights", __name__, url_prefix="/insights")


def _db():
    return current_app.get_db()


def _range(default: str):
    conn = _db()
    args = request.args.to_dict()
    args.setdefault("range", default)
    preset = args["range"] if args["range"] in (*stats.PRESETS, "all") else default
    return stats.make_range(conn, preset=preset, date_from=args.get("from") or None,
                            date_to=args.get("to") or None), preset


@bp.route("")
def index():
    return redirect(url_for("insights.binges_page"))


@bp.route("/binges")
def binges_page():
    conn = _db()
    rng, preset = _range("1y")
    span = {"start": rng.start, "end": rng.end}
    return render_template("pages/insights_binges.html", rng=rng, preset=preset,
                           totals=binges.totals(conn, **span), longest=binges.longest(conn, **span, limit=12),
                           shows=binges.by_show(conn, **span, limit=10), people=binges.leaderboard(conn, **span))


@bp.route("/transcodes")
def transcodes_page():
    conn = _db()
    rng, preset = _range("90d")
    by = {f: insights.transcode_by(conn, rng, f) for f in ("user", "product", "player", "src_video_codec",
                                                            "src_audio_codec", "src_resolution")}
    return render_template("pages/insights_transcodes.html", rng=rng, preset=preset,
                           summary=insights.transcode_summary(conn, rng), by=by, labels=insights.BY_FIELDS,
                           candidates=insights.reencode_candidates(conn, None, limit=40),
                           headroom_url=lambda q: headroom.files_url(conn, q))


def _health_args():
    lib = request.args.get("library", "")
    kind = request.args.get("type", "")
    tab = request.args.get("tab", "stale")
    return (int(lib) if lib.isdigit() else None, kind if kind in ("movie", "show") else None,
            tab if tab in insights.TABS else "stale")


def _space_users(conn):
    return conn.execute("SELECT id, COALESCE(friendly_name, username) AS name FROM users WHERE is_active = 1 "
                        "ORDER BY name COLLATE NOCASE").fetchall()


def _space_context(conn, params, rule, *, health=None, chosen=None, thens=None, page=1):
    space = clear_space.find_space(conn, params, chosen=chosen, thens=thens, page=page)
    from ..services import arr
    for r in space["rows"]:
        r["plex_url"] = arr.plex_url(conn, r["rating_key"])
    return {"space": space, "p": params, "rule": rule, "rules": clear_space.rule_sets(conn),
            "protected": clear_space.protected(conn),
            "modified": bool(rule) and rule["params"] != params, "sorts": clear_space.SORTS,
            "thens": clear_space.THENS, "people": _space_users(conn), "boxoffice": insights.boxoffice_on(conn)}


def _form_space(conn):
    """The panel's controls, ticks and choices as posted."""
    f = request.form
    params = clear_space.parse(f)
    rule = clear_space.rule_set(conn, int(f["rule_id"])) if (f.get("rule_id") or "").isdigit() else None
    shown = {int(k) for k in f.getlist("shown") if k.isdigit()}
    picked = {int(k) for k in f.getlist("pick") if k.isdigit()}
    thens = {int(k[5:]): v for k, v in f.items() if k.startswith("then_") and k[5:].isdigit()}
    sigs = {int(k[4:]): v for k, v in f.items() if k.startswith("sig_") and k[4:].isdigit()}
    page = int(f.get("page") or 1) if (f.get("page") or "1").isdigit() else 1
    # A row's tick is Marc's own once he changes it (it differs from how it was shown, `was_`), and stays his
    # (`set_`) on later re-renders; untouched rows follow the target.
    chosen = {}
    for rk in shown:
        was, before = f.get(f"was_{rk}"), f.get(f"set_{rk}")
        if was in ("0", "1") and (rk in picked) != (was == "1"):
            chosen[rk] = rk in picked
        elif before in ("on", "off"):
            chosen[rk] = before == "on"
    return params, rule, chosen, picked, thens, sigs, page


@bp.route("/library-health")
def library_health_page():
    conn = _db()
    library_id, kind, tab = _health_args()
    if tab == "cleared":
        rows = clear_space.cleared(conn)
        data = insights.library_health(conn, library_id=library_id, kind=kind)
    else:
        data = insights.library_health(conn, library_id=library_id, kind=kind)
        rows = data[tab]
    libs = conn.execute("SELECT id, name, type FROM libraries WHERE is_active = 1 AND type IN ('movie', 'show') "
                        "ORDER BY name").fetchall()
    ctx = {}
    if kind != "movie" and tab != "cleared":
        rid = request.args.get("rule", "")
        rule = clear_space.rule_set(conn, int(rid)) if rid.isdigit() else None
        params = rule["params"] if rule else clear_space.parse({})
        ctx = _space_context(conn, params, rule)
    return render_template("pages/insights_health.html", data=data, tab=tab, tabs=insights.TABS, libs=libs,
                           library_id=library_id, kind=kind, rows=rows[:100], total_rows=len(rows),
                           protected_keys=clear_space.protected_keys(conn), **ctx)


@bp.route("/library-health/protect/<int:rating_key>", methods=["POST"])
def protect_toggle(rating_key: int):
    """Protect or unprotect a show from Find space (the Stale tab's button)."""
    conn = _db()
    now_protected = rating_key not in clear_space.protected_keys(conn)
    try:
        if now_protected:
            clear_space.protect(conn, rating_key)
        else:
            clear_space.unprotect(conn, rating_key)
    except clear_space.Refused as e:
        if request.headers.get("HX-Request"):
            return str(e), 404
        flash(str(e), "error")
        now_protected = False
    row = conn.execute("SELECT title FROM media_items WHERE rating_key = ?", (rating_key,)).fetchone()
    if request.headers.get("HX-Request"):
        resp = make_response(render_template("partials/protect_button.html", rating_key=rating_key,
                                             protected=now_protected, title=row["title"] if row else ""))
        resp.headers["HX-Trigger"] = "find-space-refresh"         # the panel above re-renders its list
        return resp
    nxt = request.form.get("next") or ""
    return redirect(du_web.safe_next(nxt, url_for("insights.library_health_page", tab="stale")))


@bp.route("/library-health/find-space", methods=["POST"])
def find_space():
    conn = _db()
    params, rule, chosen, _picked, thens, _sigs, page = _form_space(conn)
    return render_template("partials/find_space_list.html",
                           **_space_context(conn, params, rule, chosen=chosen, thens=thens, page=page))


@bp.route("/library-health/find-space/protect", methods=["POST"])
def find_space_protect():
    """Protect or unprotect one show (saved against the show), then the list again with the same controls."""
    conn = _db()
    f = request.form
    try:
        if (f.get("protect") or "").isdigit():
            clear_space.protect(conn, int(f["protect"]))
        elif (f.get("unprotect") or "").isdigit():
            clear_space.unprotect(conn, int(f["unprotect"]))
    except clear_space.Refused:
        pass                                        # gone from the library since the list was drawn
    params, rule, chosen, _picked, thens, _sigs, page = _form_space(conn)
    return render_template("partials/find_space_list.html",
                           **_space_context(conn, params, rule, chosen=chosen, thens=thens, page=page))


@bp.route("/library-health/find-space/review", methods=["POST"])
def find_space_review():
    conn = _db()
    params, rule, chosen, _picked, thens, _sigs, page = _form_space(conn)
    ctx = _space_context(conn, params, rule, chosen=chosen, thens=thens, page=page)
    return render_template("partials/find_space_review.html", **ctx)


@bp.route("/library-health/find-space/delete", methods=["POST"])
def find_space_delete():
    conn = _db()
    params, rule, _chosen, picked, thens, sigs, _page = _form_space(conn)
    picks = {rk: thens.get(rk, "") for rk in picked}
    tb = sum(int(sigs.get(rk, "0:0").split(":")[1] or 0) for rk in picks) / clear_space.TB
    reason = f"Find space: {rule['name'] if rule else 'custom rules'} ({tb:.1f} TB)"
    try:
        job_id = clear_space.queue(conn, params, picks, sigs, reason=reason)
    except clear_space.Refused as e:
        flash(str(e), "error")
        return redirect(url_for("insights.library_health_page", type="show", **({"rule": rule["id"]} if rule else {})))
    flash(f"Deleting {len(picks)} {'show' if len(picks) == 1 else 'shows'} ({tb:.2f} TB) through Box Office. "
          "Results fill in below as it works through them.", "ok")
    return redirect(url_for("insights.library_health_page", tab="cleared", job=job_id))


@bp.route("/library-health/rules", methods=["POST"])
def space_rule_save():
    conn = _db()
    params = clear_space.parse(request.form)
    try:
        rid = clear_space.save_rule_set(conn, request.form.get("rule_name", ""), params)
    except clear_space.Refused as e:
        flash(str(e), "error")
        return redirect(url_for("insights.library_health_page", type="show"))
    flash("Rule set saved", "ok")
    return redirect(url_for("insights.library_health_page", type="show", rule=rid))


@bp.route("/library-health/rules/<int:rule_id>/delete", methods=["POST"])
def space_rule_delete(rule_id: int):
    clear_space.delete_rule_set(_db(), rule_id)
    flash("Rule set deleted", "ok")
    return redirect(url_for("insights.library_health_page", type="show"))


@bp.route("/library-health.csv")
def library_health_csv():
    conn = _db()
    library_id, kind, tab = _health_args()
    if tab == "cleared":
        body = clear_space.cleared_csv(clear_space.cleared(conn), stats._tz(conn))
    else:
        data = insights.library_health(conn, library_id=library_id, kind=kind)
        body = insights.health_csv(data[tab], stats._tz(conn))
    return Response(body, mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="binge-stats-{tab}.csv"'})


# -- collection ------------------------------------------------------------------------

COLLECTION_LISTS = ("reencode", "upgrades", "cutoff", "gaps", "collections", "missing_films")
ARR_LISTS = {"cutoff": ("sonarr", "radarr"), "collections": ("radarr",), "missing_films": ("radarr",)}


def _collection_rows(conn, lst: str, library_id, kind, sonarr: bool) -> list[dict]:
    if lst == "gaps":
        if kind == "movie":
            return []
        return arr.sonarr_gaps(conn) if sonarr and library_id is None else collection.gaps(conn, library_id)
    if lst == "cutoff":
        rows = arr.below_cutoff(conn)
        return [r for r in rows if not kind or (r["app"] == "radarr") == (kind == "movie")]
    if lst == "collections":
        return arr.collections(conn) if kind != "show" else []
    if lst == "missing_films":
        return arr.missing_films(conn) if kind != "show" else []
    return getattr(collection, lst)(conn, library_id, kind, limit=None)


def _add_links(conn, lst: str, rows: list[dict]) -> None:
    """Where to act on each row: Box Office to ask for what's missing, HeadRoom to convert what's big."""
    for r in rows:
        if lst == "gaps":
            r["ask_url"] = arr.boxoffice_url(conn, "tv", r.get("tmdb_id"), r.get("rating_key"))
        elif lst == "missing_films":
            r["ask_url"] = arr.boxoffice_url(conn, "film", r["tmdb_id"])
        elif lst == "collections":
            for film in r["missing"]:
                film["ask_url"] = arr.boxoffice_url(conn, "film", film["tmdb_id"])
        elif lst == "reencode":
            r["headroom_url"] = headroom.files_url(conn, r["headroom_q"])


@bp.route("/collection")
def collection_page():
    conn = _db()
    library_id, kind, _tab = _health_args()
    ready = {a: arr.ready(conn, a) for a in ("sonarr", "radarr")}
    available = [x for x in COLLECTION_LISTS if x not in ARR_LISTS or any(ready[a] for a in ARR_LISTS[x])]
    lst = request.args.get("list", "reencode")
    lst = lst if lst in available else "reencode"
    libs = conn.execute("SELECT id, name, type FROM libraries WHERE is_active = 1 AND type IN ('movie', 'show') "
                        "ORDER BY name").fetchall()
    rows = _collection_rows(conn, lst, library_id, kind, ready["sonarr"])
    _add_links(conn, lst, rows[:100])
    gap_rows = _collection_rows(conn, "gaps", library_id, kind, ready["sonarr"]) if lst != "gaps" else rows
    return render_template("pages/insights_collection.html", m=collection.makeup(conn, library_id, kind), lst=lst,
                           rows=rows[:100], total_rows=len(rows), libs=libs, library_id=library_id, kind=kind,
                           gap_count=len(gap_rows), available=available, ready=ready,
                           headroom=headroom.summary(conn), sonarr_gaps=ready["sonarr"] and library_id is None,
                           series=arr.series_summary(conn) if ready["sonarr"] else None,
                           films=arr.radarr_summary(conn) if ready["radarr"] else None)


@bp.route("/collection.csv")
def collection_csv():
    conn = _db()
    library_id, kind, _tab = _health_args()
    lst = request.args.get("list", "reencode")
    if lst not in COLLECTION_LISTS:
        lst = "reencode"
    rows = _collection_rows(conn, lst, library_id, kind, arr.ready(conn, "sonarr"))
    if lst in ARR_LISTS or (lst == "gaps" and rows and "series_id" in rows[0]):
        body = arr.to_csv(lst, rows)
    else:
        body = collection.to_csv(lst, rows)
    return Response(body, mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="binge-stats-{lst}.csv"'})


# -- downloads ---------------------------------------------------------------------------

@bp.route("/downloads")
def downloads_page():
    conn = _db()
    return render_template("pages/insights_downloads.html", d=arr.downloads(conn),
                           ready=arr.ready(conn, "sabnzbd"), configured=arr.configured(conn)["sabnzbd"])


# -- playback ----------------------------------------------------------------------------

@bp.route("/playback")
def playback_page():
    conn = _db()
    rng, preset = _range("30d")
    return render_template("pages/insights_playback.html", rng=rng, preset=preset,
                           summary=playback.summary(conn, rng),
                           by={k: playback.breakdown(conn, rng, k) for k in ("user", "device", "place", "decision")},
                           worst=playback.worst(conn, rng))
