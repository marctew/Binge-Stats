"""The safety code every sign-in needs, in one place (APP-STANDARD 4 and 9): the client's address, the lockout, the CSRF
token, where a sign-in may send you, and the security headers.

Carried into each app by the design updater (like du_flask.py): don't edit it in an app; change it in design-uniformity.
Needs Flask and nothing else. The app keeps its own passwords, users, sessions and pages.

    from . import du_web
    lockout = du_web.Lockout()

    addr = du_web.client_addr(TUNNEL_PEER)
    with lockout.attempt(addr, username) as a:              # one password app: just the address
        if a.wait:
            return login_page(error=du_web.too_many(a.wait)), 429
        a.right = check_password_hash(...)                  # left as None (it raised, say), nothing is counted
    if a.right: ...                                         # after the `with`: a wrong one has waited its second

    du_web.security_headers(app, "MYAPP")                   # once, when the app is made

The lockout is in memory, so per process: one worker (APP-STANDARD 1). ProxyFix must have x_for=0, or remote_addr is
whatever X-Forwarded-For the client makes up.
"""
import hmac
import ipaddress
import secrets
import threading
import time
from importlib import import_module
from urllib.parse import urlsplit

from flask import request, session

MUTATING = ("POST", "PUT", "PATCH", "DELETE")


# ---------- who is asking ----------
def real_addr(peer, cf_header, trusted) -> str:
    """The address to count against. CF-Connecting-IP only when `peer`, the socket's address, is `trusted`, the tunnel's
    connector: Cloudflare overwrites the header, so from there it can't be made up, and from anywhere else it can.
    No `trusted`: the header is never believed. Plain values, for servers that aren't Flask."""
    if trusted and peer == trusted:
        return (cf_header or "").strip() or peer
    return peer or "?"


def client_addr(trusted) -> str:
    """real_addr for the current request."""
    return real_addr(request.remote_addr, request.headers.get("CF-Connecting-IP"), trusted)


def from_outside(trusted) -> bool:
    """Not from the home network, for /setup (APP-STANDARD 9): through the tunnel, or an address that isn't private.
    Either Cloudflare header from anywhere counts: making one up only shuts the faker out."""
    if trusted and request.remote_addr == trusted:
        return True
    if "CF-Connecting-IP" in request.headers or "CF-Ray" in request.headers:
        return True
    try:
        return not ipaddress.ip_address(request.remote_addr or "").is_private
    except ValueError:
        return True


# ---------- the lockout ----------
class _Attempt:
    def __init__(self, lockout, keys):
        self._lockout, self._keys, self.right = lockout, keys, None
        self.wait = 0               # seconds to wait before trying again; 0 = go ahead and check the password

    def __enter__(self):
        self.wait = self._lockout._reserve(self._keys)
        return self

    def __exit__(self, kind, _value, _trace):
        if not self.wait:
            self._lockout._finish(self._keys, None if kind else self.right)
        return False


class Lockout:
    """`tries` wrong passwords within `window` seconds lock a key (an address, a username) for `window` seconds.

    A check is counted when it starts, not when it fails: passwords are slow to check on purpose, so guesses sent all at
    once would otherwise each see a clean count. A key therefore never has more than `tries` under way or failed.
    `delay`: seconds a wrong one waits before it's answered. on_lock(key): called when a key locks, to log it."""

    def __init__(self, tries=5, window=15 * 60, delay=1, on_lock=None):
        self.tries, self.window, self.delay, self.on_lock = tries, window, delay, on_lock
        self._failed = {}           # key -> times of recent wrong ones
        self._until = {}            # key -> when its lock ends
        self._busy = {}             # key -> checks under way
        self._lock = threading.Lock()

    def attempt(self, *keys) -> _Attempt:
        """One password check, counted against every key given. Use it in a `with`: see the top of this file."""
        return _Attempt(self, self._clean(keys))

    def wait(self, *keys) -> int:
        """Seconds until all of these may try again, 0 if none is locked. Only for showing: attempt() decides."""
        now = time.monotonic()
        with self._lock:
            return self._left(self._clean(keys), now)

    def clear(self):
        """Forget everything (tests)."""
        with self._lock:
            self._failed.clear()
            self._until.clear()
            self._busy.clear()

    @staticmethod
    def _clean(keys):
        # Someone else picks the username, so its length is bounded. A key given twice counts once.
        return tuple(dict.fromkeys(str(k)[:200] for k in keys if k))

    def _left(self, keys, now):
        left = max((self._until.get(k, 0) - now for k in keys), default=0)
        return int(left) + 1 if left > 0 else 0

    def _reserve(self, keys):
        now = time.monotonic()
        with self._lock:
            left = self._left(keys, now)
            if left:
                return left
            for k in keys:
                if self._busy.get(k, 0) + sum(now - t < self.window for t in self._failed.get(k, ())) >= self.tries:
                    return 1        # not locked yet, but enough checks are under way to do it
            for k in keys:
                self._busy[k] = self._busy.get(k, 0) + 1
        return 0

    def _finish(self, keys, right):
        now, locked = time.monotonic(), []
        with self._lock:
            for k in keys:          # stop counting it as under way and record it in one step, so nothing gets between
                self._busy[k] = self._busy.get(k, 0) - 1
                if self._busy[k] <= 0:
                    del self._busy[k]
                if right:
                    self._failed.pop(k, None)
            if right is not None and not right:
                # Anyone on the internet can add an address, so what's too old to matter goes.
                self._failed = {k: ts for k, ts in self._failed.items() if now - ts[-1] < self.window}
                self._until = {k: t for k, t in self._until.items() if t > now}
                for k in keys:
                    recent = [t for t in self._failed.get(k, ()) if now - t < self.window] + [now]
                    if len(recent) >= self.tries:
                        self._until[k] = now + self.window
                        self._failed.pop(k, None)
                        locked.append(k)
                    else:
                        self._failed[k] = recent
        for k in locked:
            if self.on_lock:
                self.on_lock(k)
        if right is not None and not right and self.delay:
            time.sleep(self.delay)


def too_many(seconds) -> str:
    m = max(1, -(-seconds // 60))
    return f"Too many wrong passwords. Try again in {m} minute{'' if m == 1 else 's'}."


# ---------- CSRF ----------
def csrf_token() -> str:
    """This session's token, made the first time it's asked for."""
    if not session.get("csrf"):
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def csrf_ok() -> bool:
    """The request carries the session's token, in X-CSRF-Token or a csrf_token field. Compared as bytes: compare_digest
    raises on a str that isn't ASCII."""
    want = session.get("csrf") or ""
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    return bool(want) and hmac.compare_digest(str(sent).encode(), str(want).encode())


# ---------- next= ----------
def safe_next(target, home="/") -> str:
    """`target` if it's a path on this site, otherwise `home`. Browsers strip tabs and newlines, so "/<tab>/evil" would
    become "//evil": any control character or backslash is refused outright."""
    if not target or any(ord(c) < 32 or ord(c) == 127 or c == "\\" for c in target):
        return home
    try:
        parts = urlsplit(target)
    except ValueError:
        return home
    if parts.scheme or parts.netloc or not target.startswith("/") or target.startswith("//"):
        return home
    return target


# ---------- headers ----------
CSP = {"default-src": "'self'", "img-src": "'self' data:", "script-src": "'self'", "style-src": "'self' 'unsafe-inline'",
       "connect-src": "'self'", "form-action": "'self'", "base-uri": "'self'", "frame-ancestors": "'none'"}


def security_headers(app, prefix, extra=None):
    """Send the Content-Security-Policy, X-Frame-Options, X-Content-Type-Options and Referrer-Policy on every response.

    `extra` adds sources: {"img-src": "https://tile.openstreetmap.org", "script-src": hashes}. A value may be a function,
    called for each response. Sources are added to 'self', never swapped for it, except that frame-ancestors loses its
    'none'. Pocket ID's origin goes into form-action by itself while sign-in with it is set up under `prefix`, as
    du_auth's own settings are: without it the sign-in button silently does nothing (APP-STANDARD 14).

    A header the page set itself is left alone, so a sandboxed file or a display page keeps its own. A page that sets
    its own frame-ancestors gets no X-Frame-Options, which would contradict it."""
    extra = dict(extra or {})
    try:
        du_auth = import_module(f"{__package__}.du_auth" if __package__ else "du_auth")
    except ModuleNotFoundError as e:
        if not (e.name or "").endswith("du_auth"):
            raise                   # du_auth is there, but something it needs isn't
        du_auth = None

    def policy():
        out = []
        for name in dict.fromkeys([*CSP, *extra]):
            more = extra.get(name) or ""
            more = (more() if callable(more) else more) or ""
            if name == "form-action" and du_auth:
                more = f"{more} {du_auth.form_action_source(prefix, app.config)}"
            words = f"{CSP.get(name, chr(39) + 'self' + chr(39))} {more}".split()
            if len(words) > 1:
                words = [w for w in words if w != "'none'"]
            out.append(f"{name} {' '.join(dict.fromkeys(words))}")
        return "; ".join(out)

    @app.after_request
    def _security_headers(resp):
        own = resp.headers.get("Content-Security-Policy")
        if own is None:
            own = resp.headers["Content-Security-Policy"] = policy()
        if "frame-ancestors" not in own or "frame-ancestors 'none'" in own:
            resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        return resp
