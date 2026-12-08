"""REST API, /api/v1 (SPEC.md section 16). JSON only.

Auth: `Authorization: Bearer <token>` (tokens from Settings), or the UI's
session cookie, which is how the dashboard's charts load their data. Writes
from a session also need the X-CSRF-Token header.
"""
from __future__ import annotations

import hmac
from functools import wraps

from flask import Blueprint, current_app, jsonify, request, session

from ..plex.client import PlexError
from .. import du_api
from ..services import (activity, alerts, arr, binges, collection, completion, history, insights, libraries,
                        playback, settings, stats)

bp = Blueprint("api", __name__, url_prefix="/api/v1")


def _err(code: str, message: str, status: int):
    return jsonify({"error": {"code": code, "message": message}}), status


def _db():
    return current_app.get_db()


def require(scope: str):
    """Scope check for Binge's own /api/v1 routes, which keep their {"error": {"code", "message"}} shape.
    Who's asking (header token, ?token= read token, or the admin session) is worked out by du_api."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            who = du_api.identity()
            if who is None:
                return _err("unauthorised", "Send Authorization: Bearer <token>", 401)
            if scope == "write":
                if who.scope != "write":
                    return _err("forbidden", "This token is read-only", 403)
                if who.kind == "session":
                    sent = request.headers.get("X-CSRF-Token", "")
                    if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
                        return _err("csrf", "Missing CSRF token", 400)
            return fn(*a, **kw)
        return wrapper
    return deco


def _int_arg(name: str, default=None, lo=None, hi=None):
    v = request.args.get(name)
    try:
        n = int(v) if v not in (None, "") else default
    except ValueError:
        return default
    if n is not None and lo is not None:
        n = max(lo, n)
    if n is not None and hi is not None:
        n = min(hi, n)
    return n


def _scope_args() -> dict:
    return {"user_id": _int_arg("user_id"), "library_id": _int_arg("library_id")}


def _metric() -> str:
    m = request.args.get("metric", "plays")
    return m if m in stats.METRICS else "plays"


@bp.route("/health")
def health():
    conn = _db()
    status = activity.worker_status(conn)
    srv = conn.execute("SELECT is_up FROM servers ORDER BY id LIMIT 1").fetchone()
    return jsonify({"ok": True, "worker_alive": status["alive"], "plex_up": bool(srv and srv["is_up"]),
                    "plex_configured": status["plex_configured"], "version": current_app.config["BS_VERSION"]})


# -- activity ------------------------------------------------------------------------

@bp.route("/activity")
@require("read")
def api_activity():
    sessions = activity.list_active(_db())
    return jsonify({
        "totals": activity.totals(sessions),
        "sessions": [
            {**a.session.to_dict(), "user_name": a.user_name, "started_at": a.started_at,
             "paused_s": a.paused_s, "progress_pct": round(a.progress_pct, 1)}
            for a in sessions
        ],
    })


@bp.route("/activity/<session_id>/stop", methods=["POST"])
@require("write")
def api_stop(session_id: str):
    body = request.get_json(silent=True) or {}
    try:
        activity.stop_session(_db(), session_id, body.get("message", ""))
    except LookupError as e:
        return _err("not_found", str(e), 404)
    except PlexError as e:
        return _err("plex_error", str(e), 502)
    return jsonify({"ok": True})


@bp.route("/downloads/<nzo_id>/move", methods=["POST"])
@require("write")
def api_download_move(nzo_id: str):
    from ..arr.client import ArrError
    body = request.get_json(silent=True) or {}
    try:
        res = arr.move(_db(), nzo_id, to=body.get("to"), above=body.get("above"), below=body.get("below"))
    except PermissionError as e:
        return _err("forbidden", str(e), 403)
    except ValueError as e:
        return _err("bad_request", str(e), 400)
    except ArrError as e:
        return _err("sabnzbd_error", str(e), 502)
    return jsonify({"ok": True, **res})


# -- history -------------------------------------------------------------------------

@bp.route("/history")
@require("read")
def api_history():
    conn = _db()
    args = dict(request.args)
    if "user_id" in args:
        args["user"] = args.pop("user_id")
    if "cursor" in args:
        args["before"] = args.pop("cursor")
    f = history.HistoryFilter.from_args(args)
    limit = _int_arg("limit", 50, 1, 500)
    rows, cursor = history.list_history(conn, f, settings.get(conn, "ui.timezone"), limit=limit)
    items = []
    for r in rows:
        p = {k: v for k, v in r.play.items() if k not in ("server_id", "session_id")}
        p.update(user_name=r.user_name, parts=r.parts, total_play_s=r.total_play_s, transcode_reasons=r.reasons)
        items.append(p)
    return jsonify({"items": items, "next_cursor": cursor})


# -- users / libraries / items ----------------------------------------------------------

PRIVATE_USER_KEYS = ("share_salt", "plex_uuid", "plex_protected")   # plex.tv account details stay inside Binge


@bp.route("/users")
@require("read")
def api_users():
    return jsonify({"items": [{k: v for k, v in u.items() if k not in PRIVATE_USER_KEYS}
                              for u in libraries.list_users(_db())]})


@bp.route("/users/<int:user_id>")
@require("read")
def api_user(user_id: int):
    u = libraries.get_user(_db(), user_id)
    if u is None:
        return _err("not_found", "No such user", 404)
    for k in PRIVATE_USER_KEYS:
        u.pop(k, None)
    return jsonify(u)


@bp.route("/users/<int:user_id>/stats")
@require("read")
def api_user_stats(user_id: int):
    conn = _db()
    rng = stats.range_from_args(conn, request.args)
    return jsonify({"summary": stats.summary(conn, rng, user_id=user_id),
                    "heatmap": stats.heatmap(conn, rng, user_id=user_id),
                    "top_shows": stats.top(conn, rng, kind="shows", user_id=user_id, limit=10)["items"],
                    "top_movies": stats.top(conn, rng, kind="movies", user_id=user_id, limit=10)["items"]})


@bp.route("/users/<int:user_id>", methods=["PATCH"])
@require("write")
def api_user_update(user_id: int):
    body = request.get_json(silent=True) or {}
    conn = _db()
    u = libraries.get_user(conn, user_id)
    if u is None:
        return _err("not_found", "No such user", 404)
    limits = {k: body[k] for k in ("max_streams", "max_transcodes", "limit_action", "limit_message") if k in body}
    try:
        libraries.update_user(conn, user_id,
                              friendly_name=body.get("friendly_name", u["friendly_name"]),
                              keep_history=bool(body.get("keep_history", u["keep_history"])), **limits)
    except ValueError as e:
        return _err("invalid", str(e), 400)
    return jsonify({"ok": True})


@bp.route("/users/<int:user_id>/stop", methods=["POST"])
@require("write")
def api_user_stop(user_id: int):
    conn = _db()
    if libraries.get_user(conn, user_id) is None:
        return _err("not_found", "No such user", 404)
    body = request.get_json(silent=True) or {}
    try:
        n = activity.stop_user_sessions(conn, user_id, body.get("message", ""))
    except PlexError as e:
        return _err("plex_error", str(e), 502)
    return jsonify({"ok": True, "stopped": n})


# -- alerts --------------------------------------------------------------------------

@bp.route("/alerts")
@require("read")
def api_alerts():
    items = alerts.list_alerts(_db(), include_acked=request.args.get("all") in ("1", "true"),
                               user_id=_int_arg("user_id"), limit=_int_arg("limit", 100, 1, 500))
    return jsonify({"items": items, "unacknowledged": alerts.unacked_count(_db())})


@bp.route("/alerts/<int:alert_id>/ack", methods=["POST"])
@require("write")
def api_alert_ack(alert_id: int):
    if not alerts.acknowledge(_db(), alert_id):
        return _err("not_found", "No such alert", 404)
    return jsonify({"ok": True})


@bp.route("/alerts/ack", methods=["POST"])
@require("write")
def api_alerts_ack_all():
    return jsonify({"ok": True, "acknowledged": alerts.acknowledge(_db())})


@bp.route("/libraries")
@require("read")
def api_libraries():
    return jsonify({"items": libraries.list_libraries(_db())})


@bp.route("/libraries/<int:library_id>")
@require("read")
def api_library(library_id: int):
    lib = libraries.get_library(_db(), library_id)
    if lib is None:
        return _err("not_found", "No such library", 404)
    return jsonify(lib)


@bp.route("/items/<int:rating_key>")
@require("read")
def api_item(rating_key: int):
    item = libraries.get_item(_db(), rating_key)
    if item is None:
        return _err("not_found", "No such item", 404)
    return jsonify(item)


# -- stats ---------------------------------------------------------------------------

@bp.route("/stats/summary")
@require("read")
def api_summary():
    conn = _db()
    return jsonify(stats.summary(conn, stats.range_from_args(conn, request.args), **_scope_args()))


@bp.route("/stats/timeseries")
@require("read")
def api_timeseries():
    conn = _db()
    return jsonify(stats.timeseries(conn, stats.range_from_args(conn, request.args), metric=_metric(),
                                    group=request.args.get("group"), split=request.args.get("split") or None,
                                    **_scope_args()))


@bp.route("/stats/by")
@require("read")
def api_by_period():
    conn = _db()
    return jsonify(stats.by_period(conn, stats.range_from_args(conn, request.args),
                                   dim=request.args.get("dim", "weekday"), metric=_metric(),
                                   split=request.args.get("split") or None, **_scope_args()))


@bp.route("/stats/heatmap")
@require("read")
def api_heatmap():
    conn = _db()
    m = request.args.get("metric", "watch_time")
    return jsonify(stats.heatmap(conn, stats.range_from_args(conn, request.args),
                                 metric=m if m in stats.METRICS else "watch_time", **_scope_args()))


@bp.route("/stats/breakdown")
@require("read")
def api_breakdown():
    conn = _db()
    return jsonify(stats.breakdown(conn, stats.range_from_args(conn, request.args),
                                   field=request.args.get("field", "platform"), metric=_metric(),
                                   limit=_int_arg("limit", 10, 2, 50), **_scope_args()))


@bp.route("/stats/top")
@require("read")
def api_top():
    conn = _db()
    return jsonify(stats.top(conn, stats.range_from_args(conn, request.args),
                             kind=request.args.get("kind", "shows"), metric=_metric(),
                             limit=_int_arg("limit", 10, 1, 100), **_scope_args()))


@bp.route("/stats/concurrent")
@require("read")
def api_concurrent():
    conn = _db()
    return jsonify(stats.concurrent_series(conn, stats.range_from_args(conn, request.args),
                                           group=request.args.get("group")))


@bp.route("/stats/resolution")
@require("read")
def api_resolution():
    conn = _db()
    return jsonify(stats.resolution_flow(conn, stats.range_from_args(conn, request.args)))


# -- insights ------------------------------------------------------------------------

def _health_args() -> dict:
    kind = request.args.get("type")
    return {"library_id": _int_arg("library_id"), "kind": kind if kind in ("movie", "show") else None}


@bp.route("/insights/transcodes")
@require("read")
def api_insights_transcodes():
    conn = _db()
    rng = stats.range_from_args(conn, request.args)
    return jsonify({"summary": insights.transcode_summary(conn, rng),
                    "reasons": insights.reasons(conn, rng)["items"],
                    "by": {f: insights.transcode_by(conn, rng, f, limit=20) for f in insights.BY_FIELDS},
                    "reencode_candidates": insights.reencode_candidates(conn, None, limit=_int_arg("limit", 50, 1, 500))})


@bp.route("/insights/transcodes/share")
@require("read")
def api_transcode_share():
    conn = _db()
    return jsonify(insights.decision_share(conn, stats.range_from_args(conn, request.args)))


@bp.route("/insights/transcodes/reasons")
@require("read")
def api_transcode_reasons():
    conn = _db()
    return jsonify(insights.reasons(conn, stats.range_from_args(conn, request.args)))


@bp.route("/insights/library-health")
@require("read")
def api_library_health():
    data = insights.library_health(_db(), **_health_args())
    limit = _int_arg("limit", 200, 1, 5000)
    return jsonify({"months": data["months"], "totals": data["totals"],
                    **{tab: [insights.public_row(r) for r in data[tab][:limit]]
                       for tab in insights.TABS if tab != "cleared"}})


@bp.route("/insights/binges")
@require("read")
def api_binges():
    conn = _db()
    rng = stats.range_from_args(conn, request.args)
    span = {"start": rng.start, "end": rng.end}
    user_id = _int_arg("user_id")
    return jsonify({"totals": binges.totals(conn, **span, user_id=user_id),
                    "longest": binges.longest(conn, **span, user_id=user_id, limit=_int_arg("limit", 20, 1, 200)),
                    "by_show": binges.by_show(conn, **span), "leaderboard": binges.leaderboard(conn, **span)})


@bp.route("/users/<int:user_id>/completion")
@require("read")
def api_user_completion(user_id: int):
    conn = _db()
    if libraries.get_user(conn, user_id) is None:
        return _err("not_found", "No such user", 404)
    return jsonify(completion.summary(conn, user_id))


@bp.route("/insights/collection")
@require("read")
def api_collection():
    conn = _db()
    a = _health_args()
    lib, kind, limit = a["library_id"], a["kind"], _int_arg("limit", 50, 1, 5000)
    return jsonify({"makeup": collection.makeup(conn, lib, kind),
                    "reencode": collection.reencode(conn, lib, kind, limit=limit),
                    "upgrades": collection.upgrades(conn, lib, kind, limit=limit),
                    "gaps": collection.gaps(conn, lib, limit=limit) if kind != "movie" else []})


@bp.route("/insights/playback")
@require("read")
def api_playback():
    conn = _db()
    rng = stats.range_from_args(conn, request.args)
    return jsonify({"summary": playback.summary(conn, rng),
                    "by": {k: playback.breakdown(conn, rng, k, limit=20) for k in ("user", "device", "place", "decision")},
                    "worst": playback.worst(conn, rng, limit=_int_arg("limit", 25, 1, 200))})


@bp.route("/insights/downloads")
@require("read")
def api_downloads():
    return jsonify(arr.downloads(_db()))


@bp.route("/insights/downloads/series")
@require("read")
def api_downloads_series():
    return jsonify(arr.downloads_series(_db(), days=_int_arg("days", 90, 0, 3650)))


@bp.route("/insights/arr")
@require("read")
def api_arr():
    conn = _db()
    ready = {a: arr.ready(conn, a) for a in ("sonarr", "radarr")}
    return jsonify({"apps": [{k: v for k, v in a.items() if k != "has_key"} for a in arr.view(conn)],
                    "series": arr.series_summary(conn) if ready["sonarr"] else None,
                    "films": arr.radarr_summary(conn) if ready["radarr"] else None,
                    "upcoming": arr.upcoming(conn) if ready["sonarr"] else [],
                    "gaps": arr.sonarr_gaps(conn, limit=_int_arg("limit", 50, 1, 5000)) if ready["sonarr"] else [],
                    "collections": arr.collections(conn)[:_int_arg("limit", 50, 1, 5000)] if ready["radarr"] else [],
                    "missing_films": arr.missing_films(conn) if ready["radarr"] else [],
                    "below_cutoff": arr.below_cutoff(conn)})


# -- pins (docs/API.md) ---------------------------------------------------------------------
# Every pins endpoint is about one person: ?user_id, or the Plex server owner by default.

def _pin_user():
    from ..services import pin_api
    uid = pin_api.resolve_user(_db(), _int_arg("user_id"))
    if uid is None:
        return None, _err("not_found", "No such user (and no Plex owner to default to)", 404)
    return uid, None


@bp.route("/pins")
@require("read")
def api_pins():
    from ..services import pin_api
    uid, err = _pin_user()
    return err or jsonify({"user_id": uid, "pins": pin_api.pin_list(_db(), uid)})


@bp.route("/pins/<int:tvdb_id>", methods=["PUT", "DELETE"])
@require("write")
def api_pin_set(tvdb_id: int):
    from ..services import pins
    uid, err = _pin_user()
    if err:
        return err
    conn = _db()
    if request.method == "DELETE":
        return jsonify({"tvdb_id": tvdb_id, "pinned": False, "changed": pins.unpin(conn, uid, tvdb_id)})
    if tvdb_id in pins.pinned(conn, uid):
        return jsonify({"tvdb_id": tvdb_id, "pinned": True, "changed": False})
    try:
        pins.toggle(conn, uid, tvdb_id)
    except ValueError as e:
        return _err("not_found", str(e), 404)
    return jsonify({"tvdb_id": tvdb_id, "pinned": True, "changed": True})


@bp.route("/pins/next")
@require("read")
def api_pins_next():
    from ..services import pin_api, pins
    uid, err = _pin_user()
    if err:
        return err
    nxt = pins.next_up(_db(), uid)
    return jsonify({"user_id": uid, "next": pin_api.episode(_db(), nxt) if nxt else None})


@bp.route("/pins/schedule")
@require("read")
def api_pins_schedule():
    from ..services import pin_api
    uid, err = _pin_user()
    return err or jsonify({"user_id": uid, "episodes": pin_api.schedule(
        _db(), uid, days=_int_arg("days", 7, 0, 60), back=_int_arg("back", 1, 0, 30))})


@bp.route("/pins/arrivals")
@require("read")
def api_pins_arrivals():
    from ..services import pin_api
    uid, err = _pin_user()
    return err or jsonify({"user_id": uid, "episodes": pin_api.arrivals(_db(), uid, hours=_int_arg("hours", 24, 1, 24 * 30))})


@bp.route("/pins/<any(ready, retire, discover):which>")
@require("read")
def api_pins_list(which: str):
    from ..services import pin_lists
    uid, err = _pin_user()
    if err:
        return err
    fn = {"ready": pin_lists.ready, "retire": pin_lists.retire, "discover": pin_lists.discover}[which]
    return jsonify({"user_id": uid, which: fn(_db(), uid)})


@bp.route("/pins/summary")
@require("read")
def api_pins_summary():
    from ..services import pin_api
    uid, err = _pin_user()
    return err or jsonify(pin_api.summary(_db(), uid))


@bp.route("/pins/widget")
@require("read")
def api_pins_widget():
    from ..services import pin_api
    uid, err = _pin_user()
    return err or jsonify(pin_api.widget(_db(), uid, pin_api.public_url(_db())))


def _lookup_args():
    """q and the person for the voice lookups: (q, user or None, error). No user means nobody, never the owner."""
    from ..services import shows
    conn = _db()
    q = (request.args.get("q") or "").strip()
    if not 2 <= len(q) <= 100:
        return q, None, _err("bad_request", "q must be 2 to 100 characters", 400)
    raw_id, name = request.args.get("user_id"), request.args.get("user")
    user = None
    if raw_id not in (None, ""):
        try:
            user = shows.find_user(conn, user_id=int(raw_id))
        except ValueError:
            return q, None, _err("bad_request", "user_id must be a number", 400)
        if user is None:
            return q, None, _err("not_found", "No such user", 404)
    elif name not in (None, ""):
        user = shows.find_user(conn, name=name)
        if user is None:
            return q, None, _err("not_found", "No such user", 404)
    return q, user, None


@bp.route("/shows/lookup")
@require("read")
def api_shows_lookup():
    """One show by spoken title, for voice front ends (docs/specs/show-lookup.md)."""
    from ..services import shows
    q, user, err = _lookup_args()
    if err:
        return err
    matches = shows.lookup(_db(), q, user["id"] if user else None, limit=_int_arg("limit", 5, 1, shows.LOOKUP_MAX))
    return jsonify({"q": q, "user": user, "matches": matches})


@bp.route("/films/lookup")
@require("read")
def api_films_lookup():
    """One film by spoken title: in Plex, and has this person seen it (docs/specs/film-lookup.md)."""
    from ..services import films, shows
    q, user, err = _lookup_args()
    if err:
        return err
    matches = films.lookup(_db(), q, user["id"] if user else None, limit=_int_arg("limit", 5, 1, shows.LOOKUP_MAX))
    return jsonify({"q": q, "user": user, "matches": matches})


@bp.route("/pins/poster/<int:tvdb_id>")
@require("read")
def api_pins_poster(tvdb_id: int):
    """A pinned show's poster (Plex's, else Sonarr's), so a widget can show it with just its token."""
    from ..services import pin_api
    from .routes_img import arr_poster, plex_image_response
    src = pin_api.poster_source(_db(), tvdb_id)
    if src is None:
        return _err("not_found", "No poster for that show", 404)
    if src[0] == "plex":
        return plex_image_response(src[1], "poster", request.args.get("w", "300"))
    return arr_poster("sonarr", src[1])
