"""Plex's own watched flags for every user (docs/specs/plex-watched.md): tokens, the sync job,
the merge into "has this person watched it", and Settings → Plex users."""
import re
from zoneinfo import ZoneInfo
import sqlite3

import pytest

from bingestats import db
from bingestats.plex.client import PlexAuthError, PlexError
from bingestats.plex.parse import parse_home_users, parse_shared_servers, parse_watched_page
from bingestats.services import completion, insights, libraries, pin_lists, plex_users, settings, shows, watched
from bingestats.worker import jobs_runner
from bingestats.worker.plex_watched import sync_watched

OWNER, SHARED, KID, LOCKED, STRANGER = 100, 200, 300, 400, 500
NOW = 1_800_000_000
D = 86400

SHARED_XML = """<MediaContainer>
  <SharedServer id="1" username="sarah" userID="200" accessToken="shared-tok" />
  <SharedServer id="2" username="ghost" userID="999" accessToken="ghost-tok" />
  <SharedServer id="3" username="nokey" userID="201" />
</MediaContainer>"""


def meta(rk, kind, views, last=None, guid=None):
    m = {"ratingKey": str(rk), "type": kind, "guid": guid or f"plex://{kind}/{rk}"}
    if views:
        m["viewCount"] = views
    if last:
        m["lastViewedAt"] = last
    return m


class Plex:
    """The owner's PlexClient, and (through as_user) everyone else's."""

    def __init__(self, token="owner-tok", world=None):
        self.token = token
        self.world = world or {"watched": {}, "fail": {}, "switch": {"kid-uuid": "kid-tok"},
                               "shared": SHARED_XML, "reject_filter": False, "calls": []}

    def as_user(self, token):
        return Plex(token, self.world)

    def section_watched(self, section_id, plex_type, start, size, filtered=True):
        w = self.world
        w["calls"].append((self.token, section_id, plex_type, start, filtered))
        err = w["fail"].get(self.token)
        if err:
            raise err
        if filtered and w["reject_filter"]:
            raise PlexError("bad filter", 400)
        items = w["watched"].get(self.token, {}).get((section_id, plex_type), [])
        if filtered:
            items = [m for m in items if m.get("viewCount")]
        page = items[start:start + size]
        return {"MediaContainer": {"totalSize": len(items), "size": len(page), "Metadata": page}}

    def plextv(self, path, accept="application/json"):
        if path == "/api/servers/machine-1/shared_servers":
            if isinstance(self.world["shared"], Exception):
                raise self.world["shared"]
            return self.world["shared"]
        raise PlexError(f"plex.tv{path}: HTTP 404", 404)

    def home_switch(self, uuid):
        if uuid not in self.world["switch"]:
            raise PlexError("plex.tv switch user: HTTP 403", 403)
        return self.world["switch"][uuid]


def build(c):
    c.execute("INSERT INTO servers (id, machine_id, name) VALUES (1, 'machine-1', 'Plex')")
    for uid, name, owner, home, uuid, prot in ((OWNER, "mltew", 1, 1, "own-uuid", 0), (SHARED, "sarah", 0, 0, None, 0),
                                               (KID, "kid", 0, 1, "kid-uuid", 0), (LOCKED, "locked", 0, 1, "lock-uuid", 1),
                                               (STRANGER, "stranger", 0, 0, None, 0)):
        c.execute("INSERT INTO users (id, username, is_owner, is_home, plex_uuid, plex_protected, share_salt) "
                  "VALUES (?, ?, ?, ?, ?, ?, 's')", (uid, name, owner, home, uuid, prot))
    c.execute("INSERT INTO libraries (id, server_id, name, type, is_active) VALUES (1, 1, 'TV', 'show', 1)")
    c.execute("INSERT INTO libraries (id, server_id, name, type, is_active) VALUES (2, 1, 'Films', 'movie', 1)")
    c.execute("INSERT INTO libraries (id, server_id, name, type, is_active) VALUES (3, 1, 'Music', 'artist', 1)")
    c.execute("INSERT INTO media_items (rating_key, server_id, library_id, type, guid, title, tvdb_id, added_at) "
              "VALUES (10, 1, 1, 'show', 'plex://show/s', 'Slow Burn', 111, 1)")
    for e in range(1, 5):
        c.execute("INSERT INTO media_items (rating_key, server_id, library_id, type, guid, title, grandparent_rating_key, "
                  "season_index, episode_index, added_at) VALUES (?, 1, 1, 'episode', ?, ?, 10, 1, ?, 1)",
                  (100 + e, f"plex://ep/{e}", f"Ep {e}", e))
    c.execute("INSERT INTO media_items (rating_key, server_id, library_id, type, guid, title, added_at, size_bytes) "
              "VALUES (20, 1, 2, 'movie', 'plex://movie/f', 'A Film', 1, 5000000000)")
    c.execute("INSERT INTO media_items (rating_key, server_id, library_id, type, guid, title, added_at, size_bytes) "
              "VALUES (21, 1, 2, 'movie', 'plex://movie/g', 'Unloved', 1, 9000000000)")
    return c


@pytest.fixture
def lib(conn):
    return build(conn)


@pytest.fixture
def plex():
    p = Plex()
    p.world["watched"] = {
        "owner-tok": {(1, 4): [meta(101, "episode", 1, NOW - 9 * D), meta(102, "episode", 2, NOW - 8 * D),
                               meta(103, "episode", 0)],
                      (2, 1): [meta(20, "movie", 1, NOW - 3 * D)]},
        "shared-tok": {(1, 4): [meta(101, "episode", 1, NOW - D)]},
        "kid-tok": {(2, 1): [meta(20, "movie", 3, NOW - 2 * D)]},
    }
    return p


def flags(conn, uid=None):
    q = "SELECT user_id, rating_key FROM plex_watched" + (" WHERE user_id = ?" if uid else "") + " ORDER BY 1, 2"
    return [tuple(r) for r in conn.execute(q, (uid,) if uid else ())]


def status(conn, uid):
    return dict(conn.execute("SELECT * FROM plex_user_tokens WHERE user_id = ?", (uid,)).fetchone())


# -- parsing ------------------------------------------------------------------------------------

def test_parse_shared_servers_and_home_users():
    assert parse_shared_servers(SHARED_XML) == {200: "shared-tok", 999: "ghost-tok"}
    [u] = parse_home_users({"users": [{"id": 3, "title": "kid", "uuid": "abc", "protected": True}]})
    assert u["plex_uuid"] == "abc" and u["plex_protected"] is True


def test_parse_watched_page_drops_unviewed():
    items, total = parse_watched_page({"MediaContainer": {"totalSize": 3, "Metadata": [
        meta(1, "episode", 2, 50), meta(2, "episode", 0), {"type": "episode", "viewCount": 1}]}})
    assert total == 3 and items == [{"rating_key": 1, "type": "episode", "guid": "plex://episode/1",
                                     "view_count": 2, "last_viewed_at": 50}]


# -- the sync -----------------------------------------------------------------------------------

def test_sync_reads_everyone_with_the_right_token(lib, plex):
    r = sync_watched(lib, plex, clock=lambda: NOW)
    assert r == {"users": 5, "ok": 3, "failed": 0, "no_token": 2, "items": 5}
    assert flags(lib) == [(OWNER, 20), (OWNER, 101), (OWNER, 102), (SHARED, 101), (KID, 20)]
    assert {status(lib, u)["method"] for u in (OWNER, SHARED, KID)} == {"owner", "shared", "home"}
    assert status(lib, LOCKED)["status"] == "needs_token" and "PIN" in status(lib, LOCKED)["error"]
    assert status(lib, STRANGER)["status"] == "no_token"
    assert status(lib, OWNER)["watched_items"] == 3 and status(lib, OWNER)["synced_at"] == NOW
    assert lib.execute("SELECT guid, last_viewed_at FROM plex_watched WHERE user_id = ? AND rating_key = 102",
                       (OWNER,)).fetchone()[:] == ("plex://ep/2", NOW - 8 * D)
    assert not [c for c in plex.world["calls"] if c[1] == 3]                 # music isn't read
    assert {c[0] for c in plex.world["calls"]} == {"owner-tok", "shared-tok", "kid-tok"}
    assert settings.get(lib, "plex.watched_last_sync_at") == NOW
    assert lib.execute("SELECT COUNT(*) FROM plex_user_tokens WHERE token IS NOT NULL").fetchone()[0] == 0  # never stored


def test_unmarking_in_plex_clears_the_flag(lib, plex):
    sync_watched(lib, plex, clock=lambda: NOW)
    plex.world["watched"]["owner-tok"][(1, 4)] = [meta(101, "episode", 1, NOW - 9 * D)]
    sync_watched(lib, plex, clock=lambda: NOW + 60)
    assert flags(lib, OWNER) == [(OWNER, 20), (OWNER, 101)]


def test_a_failing_user_keeps_their_flags_and_the_rest_carry_on(lib, plex):
    sync_watched(lib, plex, clock=lambda: NOW)
    plex.world["fail"]["shared-tok"] = PlexAuthError("401")
    plex.world["fail"]["kid-tok"] = PlexError("cannot connect")
    plex.world["watched"]["owner-tok"][(2, 1)].append(meta(21, "movie", 1, NOW))
    r = sync_watched(lib, plex, clock=lambda: NOW + 60)
    assert r["failed"] == 2 and r["ok"] == 1
    assert flags(lib, SHARED) == [(SHARED, 101)] and flags(lib, KID) == [(KID, 20)]
    assert status(lib, SHARED)["status"] == "failed" and status(lib, SHARED)["synced_at"] == NOW
    assert (OWNER, 21) in flags(lib, OWNER)


def test_a_library_the_user_cant_see_is_skipped(lib, plex):
    class Picky(Plex):
        def section_watched(self, section_id, *a, **kw):
            if self.token == "shared-tok" and section_id == 2:
                raise PlexError("HTTP 403", 403)
            return super().section_watched(section_id, *a, **kw)

        def as_user(self, token):
            return Picky(token, self.world)
    p = Picky(world=plex.world)
    sync_watched(lib, p, clock=lambda: NOW)
    assert status(lib, SHARED)["status"] == "ok" and flags(lib, SHARED) == [(SHARED, 101)]


def test_a_plex_that_refuses_the_filter_is_read_whole(lib, plex):
    plex.world["reject_filter"] = True
    sync_watched(lib, plex, clock=lambda: NOW)
    assert (OWNER, 103) not in flags(lib)                  # unviewed items are still dropped
    assert (OWNER, 102) in flags(lib)
    assert any(c[4] is False for c in plex.world["calls"])


def test_pasted_token_wins_and_shared_lookup_failure_is_said(lib, plex):
    lib.execute("INSERT INTO plex_user_tokens (user_id, token, source) VALUES (?, 'pasted-tok', 'manual')", (LOCKED,))
    plex.world["watched"]["pasted-tok"] = {(1, 4): [meta(104, "episode", 1, NOW)]}
    plex.world["shared"] = PlexError("plex.tv down")
    sync_watched(lib, plex, clock=lambda: NOW)
    assert flags(lib, LOCKED) == [(LOCKED, 104)] and status(lib, LOCKED)["method"] == "manual"
    assert lib.execute("SELECT token FROM plex_user_tokens WHERE user_id = ?", (LOCKED,)).fetchone()[0] == "pasted-tok"
    assert status(lib, SHARED)["status"] == "no_token" and "plex.tv down" in status(lib, SHARED)["error"]


def test_switched_off_nothing_runs_or_counts(lib, plex):
    sync_watched(lib, plex, clock=lambda: NOW)
    settings.set(lib, "plex.watched_sync", False)
    assert "skipped" in sync_watched(lib, plex, clock=lambda: NOW + 60)
    assert watched.episodes(lib) == [] and watched.movies(lib) == {}


def test_library_sync_queues_it(lib, monkeypatch):
    from bingestats.services import activity, jobs
    monkeypatch.setattr(activity, "plex_client", lambda conn: object())
    monkeypatch.setattr(jobs_runner, "sync_libraries", lambda *a, **kw: {"items": 0})
    jobs.create(lib, "library_sync")
    jobs_runner.run_job(lib, None, jobs.claim_next(lib))
    assert jobs.latest(lib, "plex_watched_sync")["status"] == "queued"


# -- the merge and its consumers ------------------------------------------------------------------

def play(c, user, rk, guid, t, watched_=1):
    c.execute("INSERT INTO plays (server_id, user_id, started_at, stopped_at, play_s, media_type, title, guid, rating_key, "
              "grandparent_guid, grandparent_rating_key, watched) VALUES (1, ?, ?, ?, 2400, 'episode', 'x', ?, ?, "
              "'plex://show/s', 10, ?)", (user, t, t + 2400, guid, rk, watched_))


def test_progress_and_lookup_count_flags(lib, plex):
    play(lib, OWNER, 101, "plex://ep/1", NOW - 20 * D)
    assert pin_lists.progress(lib, OWNER, [111])[111]["finished"] == 1
    sync_watched(lib, plex, clock=lambda: NOW)
    p = pin_lists.progress(lib, OWNER, [111])[111]
    assert (p["finished"], len(p["waiting"]), p["waiting"][0]["episode_index"]) == (2, 2, 3)
    v = pin_lists.viewing(lib, OWNER)[111]
    assert v["plays"] == 1 and v["last"] == NOW - 8 * D                  # flags move "last", not plays
    assert pin_lists.progress(lib, SHARED, [111])[111]["finished"] == 1  # Sarah's own flag only
    assert pin_lists.progress(lib, KID, [111])[111]["finished"] == 0
    [m] = shows.lookup(lib, "slow burn", OWNER, NOW)
    assert m["viewer"]["watched"] == 2 and m["viewer"]["next_up"]["code"] == "S01E03"


def test_completion_and_abandoned(lib, plex):
    settings.set(lib, "abandoned.days", 7)
    play(lib, OWNER, 101, "plex://ep/1", NOW - 60 * D)
    completion.clear_cache()
    [a] = completion.for_user(lib, OWNER, NOW)
    assert (a["watched"], a["total"]) == (1, 4) and completion.abandoned(lib, OWNER, NOW)
    sync_watched(lib, plex, clock=lambda: NOW)                           # also clears the cache
    [a] = completion.for_user(lib, OWNER, NOW)
    assert (a["watched"], a["last_played"]) == (2, NOW - 8 * D)
    assert completion.abandoned(lib, OWNER, NOW + 0) and completion.abandoned(lib, OWNER, NOW - 2 * D) == []
    [s] = completion.for_user(lib, SHARED, NOW)                           # flag-only show still shows up
    assert s["watched"] == 1


def test_library_health_never_watched(lib, plex):
    never = lambda: {r["title"] for r in insights.library_health(lib, now=NOW)["never"]}  # noqa: E731
    assert {"A Film", "Unloved", "Slow Burn"} <= never()
    sync_watched(lib, plex, clock=lambda: NOW)
    assert never() == {"Unloved"}
    film = next(r for r in insights.library_health(lib, now=NOW)["cost"] if r["title"] == "A Film")
    assert film["plays"] == 0 and film["hours"] == 0                     # not a play, no hours


def test_item_page_watchers(lib, plex):
    play(lib, SHARED, 102, "plex://ep/2", NOW - 4 * D)
    sync_watched(lib, plex, clock=lambda: NOW)
    item = libraries.get_item(lib, 10)
    by = {w["user_id"]: w for w in item["watchers"]}
    assert by[SHARED]["watched_items"] == 2 and not by[SHARED].get("plex_only")   # one play + one flag
    assert by[OWNER]["watched_items"] == 2 and by[OWNER]["plex_only"] and by[OWNER]["plays"] == 0
    film = {w["user_id"]: w for w in libraries.get_item(lib, 20)["watchers"]}
    assert set(film) == {OWNER, KID} and film[KID]["last_played"] == NOW - 2 * D


def test_wrapped_and_watch_time_ignore_flags(lib, plex):
    from bingestats.services import stats
    before = stats.summary(lib, stats.Range(0, NOW + D, ZoneInfo("UTC"), "All time"))
    sync_watched(lib, plex, clock=lambda: NOW)
    assert stats.summary(lib, stats.Range(0, NOW + D, ZoneInfo("UTC"), "All time")) == before
    assert lib.execute("SELECT COUNT(*) FROM plays").fetchone()[0] == 0


# -- Settings → Plex users --------------------------------------------------------------------------

def test_view_never_returns_a_token(lib, plex):
    lib.execute("INSERT INTO plex_user_tokens (user_id, token, source, method, status) "
                "VALUES (?, 'secret-token-abcd', 'manual', 'manual', 'ok')", (LOCKED,))
    sync_watched(lib, plex, clock=lambda: NOW)
    v = plex_users.view(lib)
    by = {u["user_id"]: u for u in v["users"]}
    assert by[LOCKED]["has_token"] and by[LOCKED]["last4"] == "abcd" and by[LOCKED]["method_label"] == "Pasted"
    assert by[OWNER]["method_label"] == "Owner" and by[KID]["method_label"] == "Automatic (Home)"
    assert by[STRANGER]["status_label"] == "No token"
    assert "secret-token" not in repr(v)


def test_save_token_checks_whose_it_is(lib, monkeypatch):
    seen = {}

    def check(conn, uid, token):
        seen["args"] = (uid, token)
        if token != "good-token-123":
            raise ValueError("That token belongs to a different Plex account")
    monkeypatch.setattr(plex_users, "check_token", check)
    with pytest.raises(ValueError):
        plex_users.save_token(lib, LOCKED, "short")
    with pytest.raises(ValueError, match="different"):
        plex_users.save_token(lib, LOCKED, "wrong-token-123")
    assert lib.execute("SELECT COUNT(*) FROM plex_user_tokens").fetchone()[0] == 0
    with pytest.raises(LookupError):
        plex_users.save_token(lib, 424242, "good-token-123")
    jid = plex_users.save_token(lib, LOCKED, " good-token-123 ")
    assert seen["args"] == (LOCKED, "good-token-123") and jid
    assert status(lib, LOCKED)["source"] == "manual" and status(lib, LOCKED)["token"] == "good-token-123"
    assert plex_users.remove_token(lib, LOCKED) and status(lib, LOCKED)["token"] is None
    assert status(lib, LOCKED)["source"] == "auto" and not plex_users.remove_token(lib, LOCKED)


def test_check_token_matches_the_account(lib, monkeypatch):
    from bingestats.services import activity

    class Acct:
        def __init__(self, account_id, server_ok=True):
            self.account_id, self.server_ok = account_id, server_ok

        def as_user(self, token):
            return self

        def plextv(self, path, accept=None):
            if self.account_id is None:
                raise PlexAuthError("401")
            return {"id": self.account_id}

        def sections(self):
            if not self.server_ok:
                raise PlexAuthError("401")
            return {}
    for acct, msg in ((Acct(None), "doesn't recognise"), (Acct(SHARED), "different Plex account"),
                      (Acct(LOCKED, server_ok=False), "won't accept")):
        monkeypatch.setattr(activity, "plex_client", lambda conn, a=acct: a)
        with pytest.raises(ValueError, match=msg):
            plex_users.check_token(lib, LOCKED, "t" * 20)
    monkeypatch.setattr(activity, "plex_client", lambda conn: Acct(LOCKED))
    plex_users.check_token(lib, LOCKED, "t" * 20)


def test_settings_card(logged_in, app_conn, monkeypatch):
    build(app_conn)
    app_conn.execute("INSERT INTO plex_user_tokens (user_id, token, source, method, status) "
                     "VALUES (?, 'secret-token-wxyz', 'manual', 'manual', 'ok')", (LOCKED,))
    app_conn.commit()
    page = logged_in.get("/settings").data.decode()
    assert 'id="plex-users"' in page and "Plex users" in page and "••••wxyz" in page
    assert "secret-token" not in page
    monkeypatch.setattr(plex_users, "check_token", lambda conn, uid, tok: None)
    r = logged_in.post(f"/settings/plex-users/{KID}/token", {"token": "kids-own-token-1"})
    assert r.status_code == 302
    assert app_conn.execute("SELECT token FROM plex_user_tokens WHERE user_id = ?", (KID,)).fetchone()[0] == "kids-own-token-1"
    assert logged_in.post("/settings/plex-users/424242/token", {"token": "kids-own-token-1"}).status_code == 404
    logged_in.post(f"/settings/plex-users/{KID}/token/delete")
    assert app_conn.execute("SELECT token FROM plex_user_tokens WHERE user_id = ?", (KID,)).fetchone()[0] is None
    logged_in.post("/settings/plex-users", {"plex.watched_sync_h": "12"})            # unticked: off
    assert settings.get(app_conn, "plex.watched_sync") is False and settings.get(app_conn, "plex.watched_sync_h") == 12
    r = logged_in.post("/settings/plex-users", {"plex.watched_sync": "on", "plex.watched_sync_h": "6", "action": "sync"})
    assert re.search(r"/jobs/\d+$", r.headers["Location"])


# -- migration -----------------------------------------------------------------------------------------

def test_m15_upgrades_an_m14_database(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    monkeypatch.setattr(db, "LATEST", 14)
    c = db.connect(path)
    db.migrate(c)
    c.execute("INSERT INTO users (id, username, share_salt) VALUES (1, 'marc', 's')")
    c.commit()
    monkeypatch.undo()
    assert db.migrate(c) == db.LATEST >= 15
    assert c.execute("SELECT plex_uuid, plex_protected FROM users WHERE id = 1").fetchone()[:] == (None, 0)
    c.execute("INSERT INTO plex_watched (user_id, rating_key, media_type, view_count, synced_at) VALUES (1, 2, 'movie', 1, 3)")
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("INSERT INTO plex_user_tokens (user_id, status) VALUES (1, 'bogus')")
    c.close()


def test_users_api_hides_plex_account_details(app, app_conn):
    from bingestats.services import api_tokens
    build(app_conn)
    ro = {"Authorization": f"Bearer {api_tokens.create(app_conn, 'w', 'read')}"}
    c = app.test_client()
    items = c.get("/api/v1/users", headers=ro).get_json()["items"]
    one = c.get(f"/api/v1/users/{KID}", headers=ro).get_json()
    for u in items + [one]:
        assert not {"plex_uuid", "plex_protected", "share_salt"} & set(u)
