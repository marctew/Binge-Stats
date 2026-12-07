"""GET /api/v1/shows/lookup and shows.lookup (docs/specs/show-lookup.md): any show by spoken title."""
from datetime import datetime, timedelta, timezone

import pytest

from bingestats.services import api_tokens, shows

NOW = int(datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc).timestamp())
D = 86400
MARC, SARAH = 5342218, 77
MOB, LAW, SVU, ORDER = 449151, 72368, 75692, 1001


def ep(c, rk, show_rk, s, e, guid, title="x"):
    c.execute("INSERT INTO media_items (rating_key, server_id, type, guid, title, grandparent_rating_key, season_index, "
              "episode_index) VALUES (?, 1, 'episode', ?, ?, ?, ?, ?)", (rk, guid, title, show_rk, s, e))


def play(c, user, show_guid, show_rk, guid, t):
    c.execute("INSERT INTO plays (server_id, user_id, started_at, stopped_at, play_s, media_type, title, guid, "
              "grandparent_guid, grandparent_rating_key, watched) VALUES (1, ?, ?, ?, 2400, 'episode', 'x', ?, ?, ?, 1)",
              (user, t, t + 2400, guid, show_guid, show_rk))


def build(c):
    c.execute("INSERT OR IGNORE INTO servers (id, machine_id, name) VALUES (1, 'm', 'Plex')")
    c.execute("INSERT INTO users (id, username, friendly_name, is_owner, share_salt) VALUES (?, 'mltew', 'Marc', 1, 's')", (MARC,))
    c.execute("INSERT INTO users (id, username, friendly_name, share_salt) VALUES (?, 'sarah', 'Sarah T', 's')", (SARAH,))
    # MobLand: in Plex and Sonarr. S01E01-E03 in Plex, plus a special. Marc has watched E01 and E02.
    c.execute("INSERT INTO media_items (rating_key, server_id, type, guid, title, tvdb_id, year) "
              "VALUES (50, 1, 'show', 'plex://show/mob', 'MobLand', ?, 2025)", (MOB,))
    for rk, e in ((501, 1), (502, 2), (503, 3)):
        ep(c, rk, 50, 1, e, f"plex://mob/{e}", f"Mob {e}")
    ep(c, 509, 50, 0, 1, "plex://mob/s1", "Special")
    play(c, MARC, "plex://show/mob", 50, "plex://mob/1", NOW - 5 * D)
    play(c, MARC, "plex://show/mob", 50, "plex://mob/2", NOW - 4 * D)
    c.execute("INSERT INTO sonarr_series (id, title, tvdb_id, status, next_airing, previous_airing) "
              "VALUES (5, 'MobLand', ?, 'continuing', ?, ?)", (MOB, NOW + 3 * D, NOW - D))
    c.executemany("INSERT INTO sonarr_episodes (series_id, season, episode, title, air_at, has_file, monitored) "
                  "VALUES (5, ?, ?, ?, ?, ?, ?)",
                  [(1, 3, "Three", NOW - 2 * D, 1, 1), (1, 4, "Four", NOW - D, 0, 1), (1, 5, "Five", NOW - D + 60, 0, 0),
                   (0, 2, "Christmas", NOW + D, 0, 1), (1, 6, "Six", NOW + 3 * D, 0, 1)])
    # Law & Order: Plex only, TMDB knows its next date.
    c.execute("INSERT INTO media_items (rating_key, server_id, type, guid, title, tvdb_id) "
              "VALUES (60, 1, 'show', 'plex://show/law', 'Law & Order', ?)", (LAW,))
    c.execute("INSERT INTO tmdb_shows (tmdb_id, tvdb_id, status, next_air_date, fetched_at) VALUES (9, ?, 'Returning Series', ?, 1)",
              (LAW, (datetime.fromtimestamp(NOW, timezone.utc) + timedelta(days=20)).strftime("%Y-%m-%d")))
    # SVU: Sonarr only, no episode rows (unpinned, outside the calendar window).
    c.execute("INSERT INTO sonarr_series (id, title, tvdb_id, status, next_airing, previous_airing) "
              "VALUES (6, 'Law & Order: Special Victims Unit', ?, 'continuing', ?, ?)", (SVU, NOW + 10 * D, NOW - 30 * D))
    # The Order: Plex only, nothing else known.
    c.execute("INSERT INTO media_items (rating_key, server_id, type, guid, title, tvdb_id) "
              "VALUES (70, 1, 'show', 'plex://show/order', 'The Order', ?)", (ORDER,))
    return c


@pytest.fixture
def lib(conn):
    return build(conn)


# -- matching -------------------------------------------------------------------------------

def test_normalise():
    assert shows.normalise("mob land") == shows.normalise("MobLand") == "mobland"
    assert shows.normalise("law and order") == shows.normalise("Law & Order") == "lawandorder"
    assert shows.normalise("The Order") == shows.normalise("order") == "order"


def test_spoken_titles_match(lib):
    assert [m["title"] for m in shows.lookup(lib, "mob land", None, NOW)] == ["MobLand"]
    hits = [m["title"] for m in shows.lookup(lib, "law and order", None, NOW)]
    assert hits == ["Law & Order", "Law & Order: Special Victims Unit"]        # exact before starts-with


def test_exact_then_starts_with_then_contains(lib):
    assert [m["tvdb_id"] for m in shows.lookup(lib, "order", None, NOW)] == [ORDER, LAW, SVU]   # "the" dropped: exact


def test_the_breaks_a_tie(lib):
    lib.execute("INSERT INTO media_items (rating_key, server_id, type, guid, title, tvdb_id) "
                "VALUES (71, 1, 'show', 'plex://show/o2', 'Order', 3003)")
    assert [m["title"] for m in shows.lookup(lib, "the order", None, NOW)][:2] == ["The Order", "Order"]
    assert [m["title"] for m in shows.lookup(lib, "order", None, NOW)][:2] == ["Order", "The Order"]


def test_limit_and_no_hits(lib):
    assert len(shows.lookup(lib, "order", None, NOW, limit=1)) == 1
    assert len(shows.lookup(lib, "o", None, NOW, limit=99)) <= shows.LOOKUP_MAX
    assert shows.lookup(lib, "nothing like it", None, NOW) == []


def test_ties_go_to_what_this_user_played_last(lib):
    c = lib
    c.execute("INSERT INTO media_items (rating_key, server_id, type, guid, title, tvdb_id) "
              "VALUES (80, 1, 'show', 'plex://show/a', 'Order Alpha', 2001)")
    c.execute("INSERT INTO media_items (rating_key, server_id, type, guid, title, tvdb_id) "
              "VALUES (81, 1, 'show', 'plex://show/z', 'Order Zulu', 2002)")
    play(c, SARAH, "plex://show/z", 81, "plex://z/1", NOW - D)
    starts = lambda uid: [m["title"] for m in shows.lookup(c, "order", uid, NOW, limit=10) if m["title"].startswith("Order")]
    assert starts(None) == ["Order Alpha", "Order Zulu"]
    assert starts(SARAH) == ["Order Zulu", "Order Alpha"]


# -- users ------------------------------------------------------------------------------------

def test_find_user(lib):
    assert shows.find_user(lib, name="MLTEW")["id"] == MARC
    assert shows.find_user(lib, name="sarah t")["id"] == SARAH            # friendly name
    assert shows.find_user(lib, user_id=SARAH)["username"] == "sarah"
    assert shows.find_user(lib, name="nobody") is None and shows.find_user(lib, name="") is None


# -- the viewer block ---------------------------------------------------------------------------

def test_viewer_for_an_unpinned_show(lib):
    [m] = shows.lookup(lib, "mobland", MARC, NOW)
    assert m["viewer"] == {"started": True, "watched": 2, "in_plex": 3, "unwatched": 1,
                           "next_up": {"code": "S01E03", "title": "Mob 3"}, "last_played_at": NOW - 4 * D}
    [s] = shows.lookup(lib, "mobland", SARAH, NOW)
    assert s["viewer"]["started"] is False and s["viewer"]["unwatched"] == 3
    assert s["viewer"]["next_up"]["code"] == "S01E01"


def test_viewer_for_a_show_not_in_plex(lib):
    [m] = shows.lookup(lib, "law and order special victims unit", MARC, NOW)
    assert m["in_plex"] is False and m["viewer"] == {"started": False, "watched": 0, "in_plex": 0, "unwatched": 0,
                                                      "next_up": None, "last_played_at": None}


def test_no_user_no_viewer(lib):
    assert all(m["viewer"] is None for m in shows.lookup(lib, "order", None, NOW))


# -- airing --------------------------------------------------------------------------------------

def test_airing_fields_from_episodes(lib):
    [m] = shows.lookup(lib, "mobland", None, NOW)
    assert (m["in_plex"], m["in_sonarr"], m["status"], m["year"]) == (True, True, "continuing", 2025)
    assert m["next_airing"]["code"] == "S01E06" and m["next_airing"]["has_file"] is False   # the special is skipped
    assert m["next_airing"]["air_local"].startswith("2026-12-10T")
    assert m["last_aired"]["code"] == "S01E05" and m["last_aired"]["in_plex"] is False
    assert m["aired_not_in_plex"] == 1                    # E04 only: E03 is in Plex, E05 isn't monitored
    assert m["outlook"] and m["outlook_label"]


def test_airing_falls_back_without_episode_rows(lib):
    [svu] = shows.lookup(lib, "law and order special", None, NOW)
    assert svu["next_airing"] == {"code": None, "title": None, "air_at": NOW + 10 * D,
                                  "air_local": svu["next_airing"]["air_local"], "has_file": None}
    assert svu["last_aired"]["air_at"] == NOW - 30 * D and svu["last_aired"]["code"] is None
    [law] = [m for m in shows.lookup(lib, "law and order", None, NOW) if m["tvdb_id"] == LAW]
    assert law["in_sonarr"] is False and law["status"] is None
    assert law["next_airing"]["code"] is None and law["next_airing"]["air_at"] > NOW + 19 * D   # TMDB's date
    assert law["last_aired"] is None and law["aired_not_in_plex"] == 0
    order = shows.lookup(lib, "the order", None, NOW)[0]
    assert order["tvdb_id"] == ORDER
    assert order["next_airing"] is None and order["outlook"] is None


# -- the route -----------------------------------------------------------------------------------

@pytest.fixture
def api(app, app_conn):
    build(app_conn)
    ro = {"Authorization": f"Bearer {api_tokens.create(app_conn, 'steve', 'read')}"}
    return app.test_client(), ro


def test_route_auth_and_validation(api):
    c, ro = api
    assert c.get("/api/v1/shows/lookup?q=mobland").status_code == 401
    assert c.get("/api/v1/shows/lookup?q=m", headers=ro).status_code == 400
    assert c.get("/api/v1/shows/lookup?q=" + "x" * 101, headers=ro).status_code == 400
    assert c.get("/api/v1/shows/lookup?q=mobland&user_id=abc", headers=ro).status_code == 400
    r = c.get("/api/v1/shows/lookup?q=mobland&user=nobody", headers=ro)
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "not_found"
    assert c.get("/api/v1/shows/lookup?q=mobland&user_id=424242", headers=ro).status_code == 404


def test_route_users(api):
    c, ro = api
    body = c.get("/api/v1/shows/lookup?q=mob%20land&user=mltew", headers=ro).get_json()
    assert body["user"] == {"id": MARC, "username": "mltew", "friendly_name": "Marc"}
    assert body["matches"][0]["viewer"]["watched"] == 2
    assert c.get("/api/v1/shows/lookup?q=mobland&user=marc", headers=ro).get_json()["user"]["id"] == MARC
    assert c.get(f"/api/v1/shows/lookup?q=mobland&user_id={SARAH}", headers=ro).get_json()["user"]["id"] == SARAH
    anon = c.get("/api/v1/shows/lookup?q=mobland", headers=ro).get_json()       # an owner exists, still nobody's
    assert anon["user"] is None and anon["matches"][0]["viewer"] is None
    assert c.get("/api/v1/shows/lookup?q=zzzz", headers=ro).get_json()["matches"] == []
