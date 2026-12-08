"""Login, setup gate and CSRF for the UI."""
from __future__ import annotations

import hmac
import secrets
import time

from flask import (Blueprint, abort, current_app, flash, redirect, render_template, request,
                   session, url_for)

from urllib.parse import urlsplit

from .. import du_api, du_auth
from ..services import accounts
from ..services import auth as auth_svc
from ..services import lockout, sso

bp = Blueprint("auth", __name__)

# Endpoints reachable without logging in.
PUBLIC = {"auth.login", "auth.setup_admin", "static", "favicon", "wrapped.public_page", "wrapped.public_image"}
# What a signed-in viewer (not the admin) may reach. Everything else sends them
# to their own home page: an allow-list, so new admin pages are closed by default.
VIEWER_ENDPOINTS = {"auth.logout", "img.plex_image", "img.arr_poster"}  # arr: posters for pinned shows not yet in Plex
VIEWER_PREFIXES = ("me.",)
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
FAIL_DELAY_S = 1.0  # a wrong password waits this long before answering (APP-STANDARD 4)


def csrf_token() -> str:
    tok = session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        session["csrf"] = tok
    return tok


def csrf_ok() -> bool:
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    want = session.get("csrf") or ""
    return bool(sent) and bool(want) and hmac.compare_digest(sent.encode(), want.encode())  # bytes: str needs ASCII


def _check_csrf() -> None:
    if not csrf_ok():
        abort(400, "Your session expired. Reload the page and try again.")


def install(app) -> None:
    app.jinja_env.globals["csrf_token"] = csrf_token
    _install_sso(app)

    @app.before_request
    def _gate():
        ep = request.endpoint or ""
        if ep.startswith(("api.", "display.")) or ep == "healthz":
            return None  # the API and display pages check tokens / the admin session themselves; health is public
        conn = app.get_db()
        if not auth_svc.admin_exists(conn):
            if ep in ("auth.setup_admin", "static", "favicon"):
                return None
            return redirect(url_for("auth.setup_admin"))
        if ep in du_auth.OPEN_ENDPOINTS:
            return None  # /auth/sso checks its own CSRF token, the callback its own state
        if ep in PUBLIC:
            if request.method not in SAFE_METHODS:
                _check_csrf()
            return None
        if session.get("viewer"):
            return _viewer_gate(conn, ep)
        if session.get("admin") and not admin_session_valid(conn):
            session.clear()
            flash("Your session has ended. Sign in again.", "error")
        if not session.get("admin"):
            if request.headers.get("HX-Request"):
                return "", 401, {"HX-Redirect": url_for("auth.login")}
            return redirect(url_for("auth.login", next=request.full_path if request.query_string else request.path))
        if request.method not in SAFE_METHODS:
            _check_csrf()
        return None


def admin_session_valid(conn) -> bool:
    """Signed in as the admin, at the admin's current generation (a password change ends older sessions)."""
    gen = session.get("admin_gen")
    return bool(session.get("admin")) and gen is not None and gen == auth_svc.generation(conn)


def sign_in_admin(conn) -> None:
    """What a right admin password does; the one place an admin session starts."""
    session.clear()
    session.permanent = True
    session["admin"] = True
    session["admin_gen"] = auth_svc.generation(conn)
    csrf_token()


def _viewer_gate(conn, ep: str):
    uid = session["viewer"]
    if not accounts.session_still_valid(conn, uid, session.get("viewer_v")):
        session.clear()
        flash("Your session has ended. Sign in again.", "error")
        return redirect(url_for("auth.login"))
    allowed = ep in VIEWER_ENDPOINTS or ep.startswith(VIEWER_PREFIXES) or \
        (ep == "img.user_avatar" and (request.view_args or {}).get("user_id") == uid)
    if not allowed:
        if request.method in SAFE_METHODS and not request.headers.get("HX-Request"):
            return redirect(url_for("me.home"))
        abort(403)
    if request.method not in SAFE_METHODS:
        _check_csrf()
    return None


def _safe_next(target: str | None) -> str:
    """A path on this site, else the home page. Control characters and backslashes are refused outright:
    browsers strip tabs and newlines, so "/<tab>/evil.example" would become "//evil.example" (APP-STANDARD 14)."""
    if target and not any(ord(c) < 32 or ord(c) == 127 or c == "\\" for c in target):
        try:
            parts = urlsplit(target)
        except ValueError:
            parts = None
        if parts and not parts.scheme and not parts.netloc and target.startswith("/") and not target.startswith("//"):
            return target
    return url_for("ui.index")


# -- Pocket ID (APP-STANDARD 14): the admin only, as a single-password app -------------------------

def _install_sso(app) -> None:
    def current():
        conn = app.get_db()
        return sso.owner(conn) if admin_session_valid(conn) else None   # a viewer or nobody: None

    du_auth.init_sso(
        app, prefix="BINGE", app_name="Binge Stats",
        find=lambda sub: sso.find(app.get_db(), sub),
        link=lambda _person, sub: sso.link(app.get_db(), sub),
        sign_in=lambda _person: sign_in_admin(app.get_db()),
        current=current, csrf_ok=csrf_ok, login_endpoint="auth.login",
        settings_endpoint="ui.settings_page", safe_next=_safe_next)


@bp.route("/settings/sso/unlink", methods=["POST"])
def sso_unlink():
    """Forget every linked Pocket ID account (admin only: the gate keeps viewers out)."""
    sso.unlink_all(current_app.get_db())
    flash("Pocket ID unlinked. Sign in with your password.", "ok")
    return redirect(url_for("ui.settings_page") + "#pocket-id")


@bp.route("/login", methods=["GET", "POST"])
def login():
    conn = current_app.get_db()
    if request.method == "POST":
        username, password = request.form.get("username", ""), request.form.get("password", "")
        keys = lockout.keys(du_api.client_address(), username)
        wait = lockout.wait_s(conn, keys)
        if wait:
            flash(lockout.describe(wait), "error")
            return render_template("pages/login.html", next=request.args.get("next")), 429
        if auth_svc.check_login(conn, username, password):
            lockout.succeeded(conn, keys)
            sign_in_admin(conn)
            return redirect(_safe_next(request.args.get("next")))
        login = accounts.check(conn, username, password)
        if login is not None:
            lockout.succeeded(conn, keys)
            session.clear()
            session.permanent = True
            session["viewer"] = login["user_id"]
            session["viewer_v"] = login["updated_at"]
            csrf_token()
            nxt = request.args.get("next") or ""
            return redirect(nxt if nxt.startswith("/me") else url_for("me.home"))
        lockout.failed(conn, keys)
        time.sleep(FAIL_DELAY_S)
        flash("Wrong username or password", "error")
    return render_template("pages/login.html", next=request.args.get("next"))


@bp.route("/logout", methods=["POST"])
def logout():
    url = du_auth.end_session_url(url_for("auth.login", _external=True))  # before clearing: it reads the session
    session.clear()
    return redirect(url or url_for("auth.login"))


@bp.route("/setup", methods=["GET", "POST"])
def setup_admin():
    conn = current_app.get_db()
    if auth_svc.admin_exists(conn):
        return redirect(url_for("ui.setup_plex"))
    error = None
    if request.method == "POST":
        _check_csrf()
        pw, pw2 = request.form.get("password", ""), request.form.get("password2", "")
        if pw != pw2:
            error = "Passwords don't match"
        else:
            try:
                auth_svc.set_admin(conn, request.form.get("username", ""), pw)
            except ValueError as e:
                error = str(e)
            else:
                sign_in_admin(conn)
                return redirect(url_for("ui.setup_plex"))
    return render_template("pages/setup_admin.html", error=error, step=1)
