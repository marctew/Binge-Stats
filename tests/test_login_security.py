"""Sign-in to APP-STANDARD 4 and 9: the login lockout and the admin's generation."""
import threading
import time

import pytest

from bingestats import db
from bingestats.services import accounts, auth, lockout, settings
from tests.conftest import ALEX, Browser

TUNNEL = {"CF-Connecting-IP": "203.0.113.9"}


def _login(app, username, password, headers=None, addr="192.168.4.20"):
    b = Browser(app.test_client())
    b.get("/login")
    return b, b.client.post("/login", data={"username": username, "password": password, "csrf_token": b.csrf},
                            headers=headers or {}, environ_base={"REMOTE_ADDR": addr})


@pytest.fixture
def admin(app_conn):
    auth.set_admin(app_conn, "marc", "correct horse")
    return app_conn


# -- the migration ----------------------------------------------------------------------------

def test_migration_18_keeps_the_admin(tmp_path, monkeypatch):
    c = db.connect(tmp_path / "v17.db")
    old = db.MIGRATIONS
    monkeypatch.setattr(db, "MIGRATIONS", old[:17])
    monkeypatch.setattr(db, "LATEST", 17)
    db.migrate(c)
    c.execute("INSERT INTO admin (id, username, password_hash, created_at) VALUES (1, 'marc', 'h', 1)")
    monkeypatch.setattr(db, "MIGRATIONS", old)
    monkeypatch.setattr(db, "LATEST", len(old))
    assert db.migrate(c) == len(old)
    assert auth.generation(c) == 1 and auth.admin_username(c) == "marc"
    assert c.execute("SELECT COUNT(*) FROM login_lockout").fetchone()[0] == 0


# -- the lockout, as a service ----------------------------------------------------------------

def test_five_failures_lock_for_fifteen_minutes(conn):
    keys = lockout.keys("1.2.3.4", "Marc")
    assert keys == ["ip:1.2.3.4", "user:marc"]
    for i in range(4):
        lockout.begin(conn, keys, now=1000 + i)
        assert lockout.wait_s(conn, keys, now=1000 + i) == 0
    lockout.begin(conn, keys, now=1010)
    assert lockout.wait_s(conn, keys, now=1010) == 900
    assert lockout.wait_s(conn, keys, now=1909) == 1
    assert lockout.wait_s(conn, keys, now=1910) == 0


def test_failures_outside_the_window_start_again(conn):
    keys = lockout.keys("1.2.3.4", "marc")
    for i in range(4):
        lockout.begin(conn, keys, now=1000 + i)
    lockout.begin(conn, keys, now=1000 + 15 * 60 + 1)     # the first four are stale
    assert lockout.wait_s(conn, keys, now=2000) == 0


def test_describe():
    assert lockout.describe(900) == "Too many wrong passwords. Try again in 15 minutes."
    assert lockout.describe(30) == "Too many wrong passwords. Try again in 1 minute."


# -- the lockout, through the login page ------------------------------------------------------

def test_lockout_per_address_on_the_lan(app, admin):
    for name in ("a", "b", "c", "d", "e"):                  # five usernames, one address
        _, r = _login(app, name, "nope")
        assert b"Wrong username or password" in r.data
    _, r = _login(app, "marc", "correct horse")             # even the right password is refused
    assert r.status_code == 429 and b"Try again in 15 minutes" in r.data
    _, r = _login(app, "marc", "correct horse", addr="192.168.4.21")
    assert r.status_code == 302                             # another address is fine


def test_lockout_per_address_through_the_tunnel(app, admin):
    for name in ("a", "b", "c", "d", "e"):                  # every tunnel request comes from cloudflared
        _login(app, name, "nope", headers=TUNNEL, addr="192.168.4.122")
    _, r = _login(app, "marc", "correct horse", headers=TUNNEL, addr="192.168.4.122")
    assert r.status_code == 429
    other = {"CF-Connecting-IP": "198.51.100.7"}            # another person through the same tunnel isn't
    _, r = _login(app, "marc", "correct horse", headers=other, addr="192.168.4.122")
    assert r.status_code == 302
    _, r = _login(app, "marc", "correct horse", addr="192.168.4.122")   # nor is cloudflared's own address
    assert r.status_code == 302


def test_lockout_per_username(app, admin):
    for i in range(5):                                      # five addresses, one username
        _login(app, "MARC", "nope", headers={"CF-Connecting-IP": f"198.51.100.{i}"})
    _, r = _login(app, "marc", "correct horse", headers={"CF-Connecting-IP": "198.51.100.99"})
    assert r.status_code == 429


def test_a_viewer_is_locked_out_too(app, admin, people):
    accounts.set_password(people, ALEX, "alex-password")
    for _ in range(5):
        _login(app, "alexp", "nope", addr="10.0.0.1")
    _, r = _login(app, "alexp", "alex-password", addr="10.0.0.2")
    assert r.status_code == 429


def test_guesses_sent_all_at_once_are_counted_too(app, admin, monkeypatch):
    """Checking a password is slow on purpose, so guesses that arrive together mustn't each see a clean count."""
    checked, lock = [], threading.Lock()

    def slow(_conn, _username, password):
        with lock:
            checked.append(password)
        time.sleep(0.3)
        return False
    monkeypatch.setattr(auth, "check_login", slow)
    statuses = []

    def guess(i):
        statuses.append(_login(app, f"user{i}", f"guess {i}")[1].status_code)
    threads = [threading.Thread(target=guess, args=(i,)) for i in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(checked) == lockout.MAX_FAILURES and statuses.count(429) == 7


def test_success_resets_the_count(app, admin):
    for _ in range(4):
        _login(app, "marc", "nope")
    _, r = _login(app, "marc", "correct horse")
    assert r.status_code == 302
    for _ in range(4):
        _login(app, "marc", "nope")
    _, r = _login(app, "marc", "correct horse")
    assert r.status_code == 302


# -- the admin's generation -------------------------------------------------------------------

def test_a_password_change_ends_other_admin_sessions(app, admin):
    first, r = _login(app, "marc", "correct horse")
    assert first.get("/settings").status_code == 200
    assert auth.set_admin(admin, "marc", "new horse battery") == 2      # e.g. `create-admin` from the CLI
    r = first.get("/settings")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert b"Your session has ended" in first.get("/login").data
    second, r = _login(app, "marc", "new horse battery")
    assert r.status_code == 302 and second.get("/settings").status_code == 200


def test_a_password_change_ends_admin_api_sessions(app, admin):
    b, _ = _login(app, "marc", "correct horse")
    assert b.client.get("/api/v1/meta").status_code == 200   # the admin session reads the standard API
    auth.set_admin(admin, "marc", "new horse battery")
    assert b.client.get("/api/v1/meta").status_code == 401


def test_a_session_from_before_the_upgrade_signs_in_again(app, admin):
    b, _ = _login(app, "marc", "correct horse")
    with b.client.session_transaction() as s:
        s.pop("admin_gen")                                  # an admin session made by the old code
    assert b.get("/settings").status_code == 302


def test_viewer_sessions_keep_their_own_version(app, admin, people):
    accounts.set_password(people, ALEX, "alex-password")
    b, r = _login(app, "alexp", "alex-password")
    assert r.status_code == 302
    auth.set_admin(admin, "marc", "new horse battery")      # the admin's change doesn't touch viewers
    assert b.get("/me").status_code == 200
    with b.client.session_transaction() as s:
        assert "admin_gen" not in s and s["viewer_v"] == accounts.get(people, ALEX)["updated_at"]


# -- first run, and the headers -----------------------------------------------------------------

def test_setup_only_works_from_the_home_network(app):
    c = app.test_client()
    assert c.get("/setup", environ_base={"REMOTE_ADDR": "192.168.4.20"}).status_code == 200
    assert c.get("/setup", environ_base={"REMOTE_ADDR": "81.2.69.160"}).status_code == 403
    assert c.get("/setup", headers=TUNNEL, environ_base={"REMOTE_ADDR": "192.168.4.122"}).status_code == 403
    assert c.post("/setup", headers=TUNNEL).status_code == 403


def _sources(resp, name):
    policy = dict(d.strip().split(" ", 1) for d in resp.headers["Content-Security-Policy"].split(";"))
    return policy[name].split()


def test_security_headers(app, admin):
    r = app.test_client().get("/login")
    assert _sources(r, "frame-ancestors") == ["'none'"] and r.headers["X-Frame-Options"] == "DENY"
    assert _sources(r, "default-src") == _sources(r, "connect-src") == ["'self'"]
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["Referrer-Policy"] == "same-origin"
    assert "https://tile.openstreetmap.org" in _sources(r, "img-src")


def test_the_policy_allows_the_map_tiles_in_settings(app, admin):
    settings.set(admin, "map.tile_url", "https://{s}.tiles.example.com:8443/{z}/{x}/{y}.png?key=abc")
    assert _sources(app.test_client().get("/login"), "img-src") == ["'self'", "data:", "https://*.tiles.example.com:8443"]
    settings.set(admin, "map.tile_url", "https://tiles.example.com; script-src *//{z}.png")     # can't add to the policy
    assert _sources(app.test_client().get("/login"), "img-src") == ["'self'", "data:"]


def test_display_pages_can_be_framed(app, app_conn):
    r = app.test_client().get("/display/now-playing")
    assert _sources(r, "frame-ancestors") == ["*"] and "X-Frame-Options" not in r.headers
    assert r.headers["Referrer-Policy"] == "no-referrer"
