"""Design Uniformity: sign in with Pocket ID, for Flask apps (APP-STANDARD.md 14).

    from .du_auth import init_sso, OPEN_ENDPOINTS as SSO_OPEN
    init_sso(app, prefix="HOMEFORM", app_name="HomeForm",
             find=find_by_sub,             # sub -> the current person with it, or None
             link=link_sub,                # (person, sub) -> None, or a message saying why not
             sign_in=sign_in,              # person -> None: the app's own sign-in, as after a password
             current=current_user)         # () -> the signed-in person, or None

Browsers apply the CSP's form-action to where a form's redirect lands, so "Sign in with Pocket ID" (a POST that
redirects to Pocket ID) and Sign out (to its end-session page) are blocked by form-action 'self' alone. Add
form_action_source("HOMEFORM") to form-action: it's Pocket ID's origin while SSO is set up, else "".

Add SSO_OPEN to the endpoints the app's before_request lets through: /auth/sso checks its own CSRF token
and the callback checks its own state. /auth/sso/link goes through the app's login and CSRF check as usual.

It adds:
    POST /auth/sso        start signing in (the login page's "Sign in with Pocket ID")
    POST /auth/sso/link   start linking the signed-in person (the Settings card's "Link Pocket ID")
    GET  /auth/callback   where Pocket ID sends the browser back

Settings, from app.config or the environment (app.config wins, for tests); without all four, SSO is off and
the partials show nothing:
    <PREFIX>_OIDC_ISSUER          https://auth.marctew.co.uk
    <PREFIX>_OIDC_CLIENT_ID
    <PREFIX>_OIDC_CLIENT_SECRET
    <PREFIX>_OIDC_REDIRECTS       the callback URLs registered in Pocket ID, separated by spaces

It knows nothing about the app's users: it only checks who Pocket ID says someone is, and only by `sub`,
never by name or email. Messages for the person (a failed sign-in, a link made) are kept in the session and
shown by templates/partials/sso_button.html and sso_card.html, so the app's own pages needn't change.

Needs Authlib 1.3 or later and requests (python3-authlib and python3-requests from apt, or the venv).

This file is shipped by Design Uniformity and copied in by the updater: don't edit it in the app.
"""
from __future__ import annotations

import hmac
import logging
import os
import time
from urllib.parse import urlencode, urlsplit

import requests
from authlib.integrations.base_client.errors import MismatchingStateError
from authlib.integrations.flask_client import OAuth
from flask import Blueprint, current_app, redirect, request, session, url_for

OPEN_ENDPOINTS = frozenset({"du_auth.start", "du_auth.callback"})
TTL = 600                       # a sign-in must come back within 10 minutes
TIMEOUT = 10                    # seconds for any call to Pocket ID
STATE = "du_sso"                # the session's record of a sign-in on its way
MESSAGE = "du_sso_msg"          # a message for the next page that shows the button or the card
VIA = "du_sso_via"              # this session came from Pocket ID

log = logging.getLogger("du_auth")
bp = Blueprint("du_auth", __name__)

# What the person sees. {app} is the app's name.
UNREACHABLE = "Couldn't reach Pocket ID, so it can't sign you in just now. Sign in with your password."
EXPIRED = "That sign-in had expired. Try again."
BAD_ANSWER = "Pocket ID's answer didn't check out, so you're not signed in. Try again."
NOT_LINKED = ("That Pocket ID account isn't linked to anyone in {app} yet. Sign in with your password, "
              "then link it in Settings.")
FORM_EXPIRED = "That form had expired. Try again."
SIGNED_OUT = "You were signed out before linking finished, so nothing was linked."
LINKED = "Linked. Next time, sign in with Pocket ID."
ALREADY_YOURS = "That Pocket ID account is already linked to you."
SOMEONE_ELSE = "That Pocket ID account is already linked to {name}."


class _SSO:
    def __init__(self, app, prefix, app_name, find, link, sign_in, current, ident, name_of, csrf_ok,
                 login_endpoint, settings_endpoint, safe_next):
        self.app = app
        self.prefix = prefix
        self.app_name = app_name
        self.find, self.link, self.sign_in, self.current = find, link, sign_in, current
        self.ident, self.name_of = ident, name_of
        self.csrf_ok = csrf_ok or _csrf_ok
        self.login_endpoint, self.settings_endpoint = login_endpoint, settings_endpoint
        self.safe_next = safe_next or _safe_next
        self._client = None
        self._client_key = None

    # ---- settings -------------------------------------------------------------------------------
    def setting(self, name):
        key = f"{self.prefix}_OIDC_{name}"
        value = self.app.config.get(key)
        if value is None:
            value = os.environ.get(key)
        return (value or "").strip()

    def enabled(self):
        return all(self.setting(n) for n in ("ISSUER", "CLIENT_ID", "CLIENT_SECRET", "REDIRECTS"))

    def redirects(self):
        return self.setting("REDIRECTS").split()

    def client(self):
        """The Authlib client, made on first use (and again if the settings change, as in tests)."""
        key = (self.setting("ISSUER"), self.setting("CLIENT_ID"), self.setting("CLIENT_SECRET"))
        if self._client is None or key != self._client_key:
            oauth = OAuth()
            oauth.init_app(self.app)
            issuer = key[0].rstrip("/")
            self._client = oauth.register(
                name="pocketid",
                client_id=key[1],
                client_secret=key[2],
                server_metadata_url=f"{issuer}/.well-known/openid-configuration",
                client_kwargs={"scope": "openid profile", "code_challenge_method": "S256",
                               "token_endpoint_auth_method": "client_secret_basic",
                               "default_timeout": TIMEOUT},
            )
            self._client_key = key
        return self._client

    # ---- helpers --------------------------------------------------------------------------------
    def say(self, text, tone="danger"):
        session[MESSAGE] = {"text": text, "tone": tone}

    def to_login(self):
        return redirect(url_for(self.login_endpoint))

    def callback_url(self):
        """This request's own callback URL, if it's one of the registered ones. Built from the request
        (ProxyFix's x_proto and x_host), so whoever came in on the LAN address goes back to it."""
        url = url_for("du_auth.callback", _external=True)
        return url if url in self.redirects() else None

    def wrong_address(self):
        listed = ", ".join(self.redirects())
        log.warning("Pocket ID sign-in from %s, which isn't in %s_OIDC_REDIRECTS",
                    url_for("du_auth.callback", _external=True), self.prefix)
        return (f"Pocket ID sign-in isn't set up for this address. Use one it's set up for: {listed}")

    def begin(self, mode, next_url, uid=None):
        if not self.enabled():
            return None, "Pocket ID sign-in isn't set up for this app."
        callback = self.callback_url()
        if not callback:
            return None, self.wrong_address()
        session[STATE] = {"mode": mode, "t": int(time.time()), "next": next_url, "uid": uid}
        try:
            return self.client().authorize_redirect(callback), None
        except requests.RequestException as e:
            log.warning("Pocket ID unreachable: %s", type(e).__name__)
            session.pop(STATE, None)
            return None, UNREACHABLE

    # ---- logout ---------------------------------------------------------------------------------
    def end_session_url(self, return_to):
        """Where Sign out should go after clearing the app's session, so Pocket ID asks for a passkey
        next time: its end-session endpoint, or None if this session didn't come from Pocket ID or
        Pocket ID can't be reached. Call it before clearing the session."""
        if not session.get(VIA) or not self.enabled():
            return None
        try:
            endpoint = self.client().load_server_metadata().get("end_session_endpoint")
        except (requests.RequestException, ValueError):
            return None
        if not endpoint:
            return None
        return f"{endpoint}?{urlencode({'client_id': self.setting('CLIENT_ID'), 'post_logout_redirect_uri': return_to})}"


def _csrf_ok():
    want = session.get("csrf")
    got = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or ""
    return bool(want) and hmac.compare_digest(str(want).encode(), str(got).encode())    # bytes: str needs ASCII


def _safe_next(target):
    """A path on this site, or "/". Browsers and Werkzeug strip tabs and newlines, so "/<tab>/evil" would become
    "//evil": any control character or backslash is refused outright, and a raw newline can't reach a header."""
    if not target or any(ord(c) < 32 or ord(c) == 127 or c == "\\" for c in target):
        return "/"
    try:
        parts = urlsplit(target)
    except ValueError:
        return "/"
    if parts.scheme or parts.netloc or not target.startswith("/") or target.startswith("//"):
        return "/"
    return target


def _sso() -> _SSO:
    return current_app.extensions["du_auth"]


# ---- routes -------------------------------------------------------------------------------------
@bp.post("/auth/sso")
def start():
    sso = _sso()
    if not sso.csrf_ok():
        sso.say(FORM_EXPIRED)
        return sso.to_login()
    response, problem = sso.begin("signin", sso.safe_next(request.form.get("next")))
    if problem:
        sso.say(problem)
        return sso.to_login()
    return response


@bp.post("/auth/sso/link")
def link():
    sso = _sso()
    me = sso.current()
    if not me:
        return sso.to_login()
    back = sso.safe_next(request.form.get("next")) if request.form.get("next") else \
        url_for(sso.settings_endpoint) if sso.settings_endpoint else (request.referrer or "/")
    response, problem = sso.begin("link", back, uid=str(sso.ident(me)))
    if problem:
        sso.say(problem)
        return redirect(back)
    return response


@bp.get("/auth/callback")
def callback():
    sso = _sso()
    state = session.pop(STATE, None)
    if not state or time.time() - state.get("t", 0) > TTL or not sso.enabled():
        sso.say(EXPIRED)
        return sso.to_login()
    back = state.get("next") or "/"
    fail_to = sso.to_login() if state["mode"] == "signin" else redirect(back)

    if request.args.get("error"):
        if request.args["error"] != "access_denied":          # access_denied: they cancelled at Pocket ID
            log.warning("Pocket ID returned an error: %s", request.args["error"])
            sso.say(BAD_ANSWER)
        return fail_to
    try:
        token = sso.client().authorize_access_token()
    except MismatchingStateError:
        sso.say(EXPIRED)
        return fail_to
    except requests.RequestException as e:
        log.warning("Pocket ID unreachable at the callback: %s", type(e).__name__)
        sso.say(UNREACHABLE)
        return fail_to
    except Exception as e:      # noqa: BLE001  bad signature, iss, aud, nonce, exp, sub... (Authlib's or joserfc's errors)
        log.warning("Pocket ID's answer was refused: %s: %s", type(e).__name__, getattr(e, "error", "") or getattr(e, "description", "") or str(e)[:200])
        sso.say(BAD_ANSWER)
        return fail_to
    claims = token.get("userinfo") or {}
    sub = claims.get("sub")
    if not sub:
        log.warning("Pocket ID's answer had no ID token subject")
        sso.say(BAD_ANSWER)
        return fail_to

    if state["mode"] == "signin":
        person = sso.find(sub)
        if not person:
            sso.say(NOT_LINKED.format(app=sso.app_name))
            return sso.to_login()
        sso.sign_in(person)
        session[VIA] = True
        return redirect(back)

    # Linking: the person who started it must still be the one signed in.
    me = sso.current()
    if not me or str(sso.ident(me)) != state.get("uid"):
        sso.say(SIGNED_OUT)
        return sso.to_login()
    holder = sso.find(sub)
    if holder and str(sso.ident(holder)) != str(sso.ident(me)):
        sso.say(SOMEONE_ELSE.format(name=sso.name_of(holder)))
        return redirect(back)
    if holder:
        sso.say(ALREADY_YOURS, "success")
    else:
        problem = sso.link(me, sub)
        if problem:
            sso.say(problem)
            return redirect(back)
        sso.say(LINKED, "success")
    session[VIA] = True             # they've just shown Pocket ID works for them
    return redirect(back)


# ---- setup --------------------------------------------------------------------------------------
def init_sso(app, *, prefix, app_name, find, link, sign_in, current,
             ident=lambda p: p["id"], name_of=lambda p: p["name"], csrf_ok=None,
             login_endpoint="auth.login", settings_endpoint=None, safe_next=None):
    """Add Pocket ID sign-in to the app. See the module's docstring."""
    sso = _SSO(app, prefix, app_name, find, link, sign_in, current, ident, name_of, csrf_ok,
               login_endpoint, settings_endpoint, safe_next)
    app.extensions["du_auth"] = sso
    app.register_blueprint(bp)

    @app.context_processor
    def _sso_globals():
        return {
            "sso_enabled": sso.enabled,
            "sso_message": lambda: session.pop(MESSAGE, None),
            "sso_via": lambda: bool(session.get(VIA)),
        }
    return sso


def form_action_source(prefix, config=None):
    """Pocket ID's origin for the CSP's form-action ("https://auth.marctew.co.uk"), or "" while SSO isn't set up.
    Reads <PREFIX>_OIDC_ISSUER from `config` (the app's config, if given) or the environment."""
    from urllib.parse import urlsplit
    issuer = ((config or {}).get(f"{prefix}_OIDC_ISSUER") or os.environ.get(f"{prefix}_OIDC_ISSUER") or "").strip()
    u = urlsplit(issuer)
    return f"{u.scheme}://{u.netloc}" if u.scheme in ("https", "http") and u.netloc else ""


def end_session_url(return_to):
    """For the app's Sign out: see _SSO.end_session_url."""
    sso = current_app.extensions.get("du_auth")
    return sso.end_session_url(return_to) if sso else None


def came_via_sso():
    """True when this session was signed in (or linked) through Pocket ID, as the app's
    "Only sign in with Pocket ID" switch requires."""
    return bool(session.get(VIA))
