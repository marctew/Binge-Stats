import copy
import json
import re
from pathlib import Path

import pytest

from bingestats import create_app, db
from bingestats.plex.client import PlexError
from bingestats.services import auth, settings

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / "plex" / name).read_text())


ALEX, SAM, KID, GONE = 11, 22, 33, 44       # the people in `people`


class Clock:
    def __init__(self, t: float = 1_800_000_000):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class FakePlex:
    """Stands in for PlexClient in poller tests."""

    def __init__(self):
        self.sessions_data = load_fixture("sessions_empty.json")
        self.metadata_data: dict[int, dict] = {5001: load_fixture("metadata_5001.json")}
        self.fail = False
        self.metadata_calls = 0
        self.terminated: list[tuple[str, str]] = []

    def identity(self):
        if self.fail:
            raise PlexError("down")
        return load_fixture("identity.json")

    def root(self):
        return load_fixture("root.json")

    def sessions(self):
        if self.fail:
            raise PlexError("cannot connect")
        return copy.deepcopy(self.sessions_data)

    def metadata(self, rating_key):
        self.metadata_calls += 1
        if int(rating_key) not in self.metadata_data:
            raise PlexError("HTTP 404")
        return copy.deepcopy(self.metadata_data[int(rating_key)])

    def terminate(self, session_id, reason):
        self.terminated.append((session_id, reason))

    # library + users ------------------------------------------------------------
    library: dict = {}       # (section_id, plex_type) -> list of Metadata dicts
    sections_list: list = []
    page_calls: int = 0
    plextv_data: dict = {}

    def sections(self):
        return {"MediaContainer": {"Directory": self.sections_list}}

    def section_items(self, section_id, plex_type, start, size):
        self.page_calls += 1
        items = self.library.get((int(section_id), int(plex_type)), [])
        return {"MediaContainer": {"totalSize": len(items), "size": len(items[start:start + size]),
                                   "Metadata": copy.deepcopy(items[start:start + size])}}

    def section_recent(self, section_id, plex_type, size=30):
        items = sorted(self.library.get((int(section_id), int(plex_type)), []),
                       key=lambda m: -int(m.get("addedAt") or 0))[:size]
        return {"MediaContainer": {"totalSize": len(items), "size": len(items), "Metadata": copy.deepcopy(items)}}

    def plextv(self, path, accept="application/json"):
        if path not in self.plextv_data:
            raise PlexError(f"plex.tv{path}: HTTP 404")
        return copy.deepcopy(self.plextv_data[path])

    # helpers for tests
    def play(self, *names_or_dicts):
        metas = []
        for n in names_or_dicts:
            d = load_fixture(n) if isinstance(n, str) else n
            metas.extend(d["MediaContainer"]["Metadata"])
        self.sessions_data = {"MediaContainer": {"size": len(metas), "Metadata": metas}}

    def stop_all(self):
        self.sessions_data = load_fixture("sessions_empty.json")

    def meta(self, index=0):
        return self.sessions_data["MediaContainer"]["Metadata"][index]


@pytest.fixture(autouse=True)
def _no_login_delay(monkeypatch):
    """A wrong password waits a second in the app; not in the tests."""
    from bingestats.web import auth as web_auth
    monkeypatch.setattr(web_auth, "FAIL_DELAY_S", 0)


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.db")
    db.migrate(c)
    yield c
    c.close()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def plex():
    return FakePlex()


@pytest.fixture
def app(tmp_path):
    app = create_app(str(tmp_path / "data"), testing=True)
    return app


@pytest.fixture
def app_conn(app):
    c = db.connect(app.config["BS_CONFIG"].db_path)
    yield c
    c.close()


class Browser:
    """Test client that tracks the CSRF token like a real page would."""

    def __init__(self, client):
        self.client = client
        self.csrf = None

    def get(self, url, **kw):
        r = self.client.get(url, **kw)
        m = re.search(rb'name="csrf_token" value="([^"]+)"', r.data) or \
            re.search(rb'"X-CSRF-Token": "([^"]+)"', r.data)
        if m:
            self.csrf = m.group(1).decode()
        return r

    def post(self, url, data=None, headers=None, **kw):
        if self.csrf is None:
            self.get("/login")
        data = dict(data or {})
        data.setdefault("csrf_token", self.csrf)
        return self.client.post(url, data=data, headers=headers or {}, **kw)


@pytest.fixture
def browser(app):
    return Browser(app.test_client())


@pytest.fixture
def logged_in(app, app_conn, browser):
    auth.set_admin(app_conn, "marc", "correct horse")
    settings.set(app_conn, "plex.url", "http://plex.test:32400")
    settings.set(app_conn, "plex.token", "tok")
    browser.get("/login")
    r = browser.post("/login", {"username": "marc", "password": "correct horse"})
    assert r.status_code == 302
    browser.get("/settings")  # login rotates the session, so pick up the new CSRF token
    return browser


@pytest.fixture
def people(app_conn):
    c = app_conn
    c.execute("INSERT INTO servers (id, machine_id, name, is_up) VALUES (1, 'm', 'Plex', 1)")
    for uid, username, name, active in ((ALEX, "alexp", "Alex", 1), (SAM, "samr", "Sam", 1), (KID, None, "Kiddo", 1),
                                        (GONE, "gonegirl", "Gone", 0)):
        c.execute("INSERT INTO users (id, username, friendly_name, is_active, share_salt) VALUES (?, ?, ?, ?, 's')",
                  (uid, username, name, active))
    for uid, title, t in ((ALEX, "Alex Film", 1_790_000_000), (SAM, "Sam Secret Film", 1_790_000_100)):
        c.execute("INSERT INTO plays (server_id, user_id, started_at, stopped_at, play_s, media_type, title, ip_address, "
                  "player_title) VALUES (1, ?, ?, ?, 3600, 'movie', ?, '81.2.69.160', 'TV')", (uid, t, t + 3600, title))
    return c
