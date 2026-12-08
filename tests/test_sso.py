"""Sign in with Pocket ID (APP-STANDARD 14), the admin only, as a single-password app. Pocket ID is stubbed:
du_auth's OAuth client is swapped for a fake that answers with a chosen `sub`."""
import re

import pytest
from flask import redirect

from bingestats import create_app, du_auth
from bingestats.services import accounts, auth, lockout, settings, sso
from tests.conftest import Browser
from tests.test_viewers import ALEX, people  # noqa: F401  (fixture)

ISSUER = "https://auth.marctew.co.uk"
END_SESSION = ISSUER + "/api/oidc/end-session"
LAN = "http://localhost/auth/callback"                  # the test client's own address
PUBLIC = "https://binge.marctew.co.uk/auth/callback"


class FakePocketID:
    """Stands in for Authlib's client: remembers the callback it was given and answers with `sub`."""
    def __init__(self):
        self.sub = "sub-marc"
        self.error = None
        self.callbacks = []

    def authorize_redirect(self, callback):
        self.callbacks.append(callback)
        return redirect(ISSUER + "/authorize?fake=1")

    def authorize_access_token(self):
        if self.error:
            raise self.error
        return {"userinfo": {"sub": self.sub} if self.sub else {}}

    def load_server_metadata(self):
        return {"end_session_endpoint": END_SESSION}


def _sso_on(app):
    app.config.update(BINGE_OIDC_ISSUER=ISSUER, BINGE_OIDC_CLIENT_ID="binge",
                      BINGE_OIDC_CLIENT_SECRET="not-a-real-secret", BINGE_OIDC_REDIRECTS=f"{PUBLIC} {LAN}")


@pytest.fixture
def fake(app, monkeypatch):
    f = FakePocketID()
    monkeypatch.setattr(du_auth._SSO, "client", lambda self: f)
    return f


@pytest.fixture
def on(app, fake):
    _sso_on(app)
    return fake


def _new_browser(app):
    b = Browser(app.test_client())
    b.get("/login")
    return b


def _pocket_id_sign_in(app, b=None, **kw):
    b = b or _new_browser(app)
    r = b.post("/auth/sso", kw.pop("data", {}), **kw)
    assert r.status_code == 302 and r.headers["Location"].startswith(ISSUER), r.data
    return b, b.client.get("/auth/callback?code=c&state=s", **kw)


def _link(b):
    b.get("/settings")
    r = b.post("/auth/sso/link", {"next": "/settings#pocket-id"})
    assert r.headers["Location"].startswith(ISSUER)
    return b.client.get("/auth/callback?code=c&state=s")


# -- off ----------------------------------------------------------------------------------------

def test_off_without_the_settings(app, logged_in, fake):
    assert b"Pocket ID" not in logged_in.client.get("/login").data
    assert b"Pocket ID" not in logged_in.get("/settings").data
    b = _new_browser(app)
    r = b.post("/auth/sso")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login") and not fake.callbacks
    with b.client.session_transaction() as s:
        assert not s.get("admin")


# -- on -----------------------------------------------------------------------------------------

def test_the_button_shows_and_the_password_button_steps_back(app, logged_in, on):
    page = _new_browser(app).get("/login").data.decode()
    assert "Sign in with Pocket ID" in page and 'action="/auth/sso"' in page
    assert re.search(r'<button class="btn-ghost w-full">Sign in</button>', page)
    assert "Content-Security-Policy" not in logged_in.client.get("/login").headers   # Binge sends none
    assert "Link Pocket ID" in logged_in.get("/settings").data.decode()


def test_link_sign_out_and_sign_in(app, logged_in, on, app_conn):
    r = _link(logged_in)
    assert r.headers["Location"].endswith("/settings#pocket-id")
    assert sso.subs(app_conn) == ["sub-marc"]
    page = logged_in.get("/settings").data.decode()
    assert "Linked. Next time, sign in with Pocket ID." in page and "Linked to Pocket ID" in page

    r = logged_in.post("/logout")                          # came through linking, so Pocket ID's sign-out
    assert r.headers["Location"].startswith(END_SESSION)
    assert "post_logout_redirect_uri=http%3A%2F%2Flocalhost%2Flogin" in r.headers["Location"]
    assert logged_in.client.get("/settings").status_code == 302

    b = _new_browser(app)
    old_csrf = b.csrf
    b, r = _pocket_id_sign_in(app, b)
    assert r.status_code == 302 and r.headers["Location"] == "/"
    with b.client.session_transaction() as s:
        assert s["admin"] and s["admin_gen"] == auth.generation(app_conn) and s["csrf"] != old_csrf
    assert b.get("/settings").status_code == 200


def test_sign_in_keeps_next(app, logged_in, on, app_conn):
    sso.link(app_conn, "sub-marc")
    b = _new_browser(app)
    b, r = _pocket_id_sign_in(app, b, data={"next": "/history"})
    assert r.headers["Location"] == "/history"
    b2 = _new_browser(app)
    b2, r = _pocket_id_sign_in(app, b2, data={"next": "/\t/evil.example"})
    assert r.headers["Location"] == "/"


def test_an_unlinked_sub_gets_no_session(app, logged_in, on):
    b, r = _pocket_id_sign_in(app)
    assert r.headers["Location"].endswith("/login")
    with b.client.session_transaction() as s:
        assert not s.get("admin")
    assert "isn&#39;t linked to anyone in Binge Stats yet" in b.client.get("/login").data.decode()


def test_refused_and_cancelled_answers_dont_count(app, logged_in, on, app_conn):
    sso.link(app_conn, "sub-marc")
    on.error = ValueError("bad signature")
    b, r = _pocket_id_sign_in(app)
    assert r.headers["Location"].endswith("/login")
    with b.client.session_transaction() as s:
        assert not s.get("admin")
    assert "didn&#39;t check out" in b.client.get("/login").data.decode()
    b2 = _new_browser(app)
    b2.post("/auth/sso")
    r = b2.client.get("/auth/callback?error=access_denied&state=s")
    assert r.headers["Location"].endswith("/login")
    assert app_conn.execute("SELECT COUNT(*) FROM login_lockout").fetchone()[0] == 0


def test_two_subjects_then_unlink(app, logged_in, on, app_conn):
    _link(logged_in)
    on.sub = "sub-sarah"
    _link(logged_in)
    assert sso.subs(app_conn) == ["sub-marc", "sub-sarah"]
    on.sub = "sub-marc"
    _link(logged_in)                                       # linking twice is fine
    assert sso.subs(app_conn) == ["sub-marc", "sub-sarah"]
    r = logged_in.post("/settings/sso/unlink")
    assert r.status_code == 302 and sso.subs(app_conn) == []
    for sub in ("sub-marc", "sub-sarah"):
        on.sub = sub
        b, r = _pocket_id_sign_in(app)
        assert r.headers["Location"].endswith("/login")


def test_a_password_change_ends_pocket_id_sessions_and_keeps_the_links(app, logged_in, on, app_conn):
    sso.link(app_conn, "sub-marc")
    b, _ = _pocket_id_sign_in(app)
    assert b.get("/settings").status_code == 200
    auth.set_admin(app_conn, "marc", "new horse battery")
    assert b.get("/settings").status_code == 302
    assert sso.subs(app_conn) == ["sub-marc"]
    b, r = _pocket_id_sign_in(app)
    assert b.get("/settings").status_code == 200


def test_no_admin_means_no_sign_in(app, app_conn, on):
    settings.set(app_conn, "auth.sso_subs", ["sub-marc"])  # left over somehow
    assert sso.find(app_conn, "sub-marc") is None
    r = app.test_client().get("/login")
    assert r.status_code == 302 and "/setup" in r.headers["Location"]


def test_sign_out_without_pocket_id(app, logged_in, on):
    r = logged_in.post("/logout")                          # signed in with the password: straight to /login
    assert r.headers["Location"].endswith("/login")


def test_sign_out_with_sso_off(app, logged_in, fake):
    assert logged_in.post("/logout").headers["Location"].endswith("/login")


def test_lockout_still_applies_to_passwords_with_sso_on(app, logged_in, on, app_conn):
    sso.link(app_conn, "sub-marc")
    b = _new_browser(app)
    for _ in range(5):
        b.post("/login", {"username": "marc", "password": "nope"})
    r = b.post("/login", {"username": "marc", "password": "correct horse"})
    assert r.status_code == 429
    b, r = _pocket_id_sign_in(app)                         # Pocket ID isn't a password: it still works
    assert r.headers["Location"] == "/" and b.get("/settings").status_code == 200


# -- viewers ------------------------------------------------------------------------------------

@pytest.fixture
def viewer(app, logged_in, people, on):  # noqa: F811
    accounts.set_password(people, ALEX, "alex-password")
    b = _new_browser(app)
    assert b.post("/login", {"username": "alexp", "password": "alex-password"}).status_code == 302
    b.get("/me")
    return b


def test_a_viewer_cant_link_or_unlink(app, viewer, app_conn):
    sso.link(app_conn, "sub-marc")
    assert viewer.post("/auth/sso/link").status_code == 403
    assert viewer.post("/settings/sso/unlink").status_code == 403
    assert sso.subs(app_conn) == ["sub-marc"]
    with app.test_request_context():
        from flask import session
        session["viewer"] = ALEX
        assert app.extensions["du_auth"].current() is None


def test_a_viewers_login_page_still_works(app, viewer):
    assert viewer.get("/me").status_code == 200


# -- the callback address -------------------------------------------------------------------------

def test_an_unlisted_address_is_refused(app, logged_in, on):
    app.config["BINGE_OIDC_REDIRECTS"] = PUBLIC          # the LAN address left out
    b = _new_browser(app)
    r = b.post("/auth/sso")
    assert r.headers["Location"].endswith("/login") and not on.callbacks
    assert "set up for this address" in b.client.get("/login").data.decode()


@pytest.fixture
def proxied_app(tmp_path):
    data = tmp_path / "pdata"
    data.mkdir()
    (data / "config.toml").write_text('secret_key = "test-secret"\nlog_level = "INFO"\n'
                                      'trusted_proxies = ["192.168.4.122"]\n')
    app = create_app(str(data), testing=True)
    _sso_on(app)
    return app


def test_tunnel_and_lan_each_build_their_own_callback(proxied_app, monkeypatch):
    f = FakePocketID()
    monkeypatch.setattr(du_auth._SSO, "client", lambda self: f)
    from bingestats import db
    c = db.connect(proxied_app.config["BS_CONFIG"].db_path)
    auth.set_admin(c, "marc", "correct horse")
    sso.link(c, "sub-marc")
    tunnel = {"Host": "binge.marctew.co.uk", "X-Forwarded-Proto": "https", "CF-Connecting-IP": "203.0.113.9"}
    b = Browser(proxied_app.test_client())
    b.client.get("/login", headers=tunnel)
    b.get("/login", headers=tunnel)
    b, r = _pocket_id_sign_in(proxied_app, b, headers=tunnel)
    assert f.callbacks[-1] == PUBLIC and r.headers["Location"] == "/"
    lan = Browser(proxied_app.test_client())
    lan.get("/login")
    _pocket_id_sign_in(proxied_app, lan)
    assert f.callbacks[-1] == LAN
