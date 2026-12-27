"""Home's Next up, History's chips and day headings, and the links to Box Office."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from bingestats.services import accounts, arr, history, pin_lists, pins, settings
from tests.conftest import ALEX, Browser
from tests.test_arr import connect

LON = ZoneInfo("Europe/London")
NOW = int(datetime(2026, 12, 27, 18, 0, tzinfo=LON).timestamp())
D = 86400


@pytest.fixture
def shows(app_conn):
    c = app_conn
    connect(c)
    c.execute("INSERT OR IGNORE INTO servers (id, machine_id, name, is_up) VALUES (1, 'm', 'Plex', 1)")
    c.execute("INSERT INTO users (id, username, friendly_name, is_owner, share_salt) VALUES (1, 'marc', 'Marc', 1, 's')")
    now = int(datetime.now().timestamp())
    for n, (name, added) in enumerate((("Old Show", now - 90 * D), ("Fresh Show", now - D), ("Unpinned", now - D)), 1):
        c.execute("INSERT INTO media_items (rating_key, server_id, type, title, tvdb_id) VALUES (?, 1, 'show', ?, ?)",
                  (n * 100, name, n))
        for e in (1, 2):
            c.execute("INSERT INTO media_items (rating_key, server_id, type, guid, title, grandparent_rating_key, season_index, "
                      "episode_index, added_at) VALUES (?, 1, 'episode', ?, ?, ?, 1, ?, ?)",
                      (n * 100 + e, f"g{n}{e}", f"Part {e}", n * 100, e, added))
    return c


def test_next_up_is_first_on_home(logged_in, shows):
    page = logged_in.get("/").data.decode()
    assert "Next up" in page and "Pin the shows you follow" in page
    pins.pin(shows, 1, 1)
    pins.pin(shows, 1, 2)
    page = logged_in.get("/").data.decode()
    assert page.index("Next up") < page.index("Plays today")
    assert page.index("Fresh Show") < page.index("Old Show") and "Unpinned</div>" not in page
    assert "%2Flibrary%2Fmetadata%2F201" in page and "2 waiting" in page and page.count(">New</span>") == 1
    assert "All 2 →" in page


def test_next_up_when_up_to_date_and_without_sonarr(logged_in, shows):
    pins.pin(shows, 1, 1)
    for e in (1, 2):
        shows.execute("INSERT INTO plays (server_id, user_id, started_at, stopped_at, play_s, media_type, title, guid, "
                      "grandparent_rating_key, watched) VALUES (1, 1, 5, 6, 1, 'episode', 'x', ?, 100, 1)", (f"g1{e}",))
    assert pin_lists.next_up(shows, 1) == {"rows": [], "total": 0, "pins": 1}
    # the "&#39;" is Jinja's: the page says You're
    assert "up to date: nothing new to watch" in logged_in.get("/").data.decode()
    settings.set(shows, "sonarr.url", "")
    assert pin_lists.next_up(shows, 1) is None and "Next up" not in logged_in.get("/").data.decode()


def test_a_viewer_gets_their_own_next_up(app, logged_in, shows):
    shows.execute("INSERT INTO users (id, username, friendly_name, share_salt) VALUES (?, 'alexp', 'Alex', 's')", (ALEX,))
    accounts.set_password(shows, ALEX, "alex-password")
    pins.pin(shows, 1, 1)
    pins.pin(shows, ALEX, 2)
    b = Browser(app.test_client())
    b.get("/login")
    b.post("/login", {"username": "alexp", "password": "alex-password"})
    page = b.get("/me").data.decode()
    assert "Fresh Show" in page and "Old Show" not in page and 'href="/me/calendar/ready"' in page
    assert 'href="/calendar' not in page and "/item/" not in page


# -- history ------------------------------------------------------------------------------------

def play(c, at, title="Film", mt="movie", dec="direct_play"):
    c.execute("INSERT OR IGNORE INTO users (id, username, friendly_name, share_salt) VALUES (1, 'marc', 'Marc', 's')")
    c.execute("INSERT INTO plays (server_id, user_id, started_at, stopped_at, play_s, media_type, title, decision) "
              "VALUES (1, 1, ?, ?, 60, ?, ?, ?)", (int(at), int(at) + 60, mt, title, dec))


def test_days_are_headed_once_even_across_load_more(conn):
    conn.execute("INSERT INTO servers (id, machine_id, name) VALUES (1, 'm', 'Plex')")
    for at in (NOW, NOW - 3600, NOW - 2 * 3600, NOW - D, NOW - 5 * D, NOW - 400 * D):
        play(conn, at)
    f = history.HistoryFilter()
    first, cursor = history.list_history(conn, f, "Europe/London", limit=2, now=NOW)
    assert [r.day for r in first] == ["Today", None]
    f.before = cursor
    rest, cursor = history.list_history(conn, f, "Europe/London", now=NOW)
    assert [r.day for r in rest] == [None, "Yesterday", "Tuesday 22 December", "Saturday 22 November 2025"]
    for bad in ("x:1", "99999999999999999:1", "1"):
        f.before = bad
        history.list_history(conn, f, "Europe/London", now=NOW)


def test_days_are_local(conn):
    conn.execute("INSERT INTO servers (id, machine_id, name) VALUES (1, 'm', 'Plex')")
    midnight = datetime(2026, 7, 2, 0, 30, tzinfo=LON).timestamp()          # 23:30 the day before in UTC
    play(conn, midnight)
    play(conn, midnight - 3600)
    rows, _ = history.list_history(conn, history.HistoryFilter(), "Europe/London", now=midnight + 60)
    assert [r.day for r in rows] == ["Today", "Yesterday"]


def test_chips_turn_on_and_off_and_keep_the_rest():
    def chips(**args):
        f = history.HistoryFilter.from_args(args)
        return {c["label"]: c for c in history.chips(f, "Europe/London", now=NOW)}
    c = chips()
    assert c["All"]["on"] and c["Films"]["args"] == {"type": "movie"} and c["Last 7 days"]["args"] == {"from": "2026-12-21"}
    c = chips(type="movie", q="ferry", user="3")
    assert c["Films"]["on"] and not c["All"]["on"] and c["All"]["args"] == {}
    assert c["Films"]["args"] == {"q": "ferry", "user": 3}
    assert c["TV"]["args"] == {"type": "episode", "q": "ferry", "user": 3}
    c = chips(**{"from": "2026-12-21", "decision": "transcode"})
    assert c["Last 7 days"]["on"] and c["Last 7 days"]["args"] == {"decision": "transcode"}
    assert not chips(**{"from": "2026-12-21", "to": "2026-12-22"})["Last 7 days"]["on"]


def test_history_page(logged_in, app_conn):
    app_conn.execute("INSERT OR IGNORE INTO servers (id, machine_id, name) VALUES (1, 'm', 'Plex')")
    today = datetime.now(LON).replace(hour=0, minute=0, second=5)
    for i in range(60):
        play(app_conn, today.timestamp() + i, f"Film {i}")
    play(app_conn, (today - timedelta(days=1)).timestamp(), "A Transcode", dec="transcode")
    page = logged_in.get("/history").data.decode()
    assert page.count(">Today</th>") == 1 and 'aria-current="true">All</a>' in page
    cursor = page.split("before=")[1].split('"')[0].replace("%3A", ":").replace("&amp;", "&")
    more = logged_in.get(f"/history?before={cursor}", headers={"HX-Request": "true"}).data.decode()
    assert ">Today</th>" not in more and ">Yesterday</th>" in more
    page = logged_in.get("/history?decision=transcode").data.decode()
    assert "A Transcode" in page and "Film 3" not in page and 'aria-current="true">Transcoded</a>' in page


# -- Box Office links ------------------------------------------------------------------------------

def test_box_office_links(app_conn):
    assert arr.boxoffice_url(app_conn, "film", 603) is None                 # not set up
    settings.set(app_conn, "boxoffice.url", "http://bo.test:8797")
    assert arr.boxoffice_url(app_conn, "film", 603) == "http://bo.test:8797/film/603"
    settings.set(app_conn, "boxoffice.link_url", "https://bo.example/")
    assert arr.boxoffice_url(app_conn, "tv", 1399, 10) == "https://bo.example/tv/1399"
    assert arr.boxoffice_url(app_conn, "tv", None, 10) == "https://bo.example/library/open/10"
    assert arr.boxoffice_url(app_conn, "tv", None, None) is None


def test_collection_links_whats_missing_to_box_office(logged_in, app_conn):
    connect(app_conn)
    app_conn.execute("INSERT OR REPLACE INTO arr_status (app, ok, info, last_sync_at) VALUES ('radarr', 1, '{}', 5), ('sonarr', 1, '{}', 5)")
    app_conn.execute("INSERT INTO radarr_collections (tmdb_id, title, monitored, movies) VALUES (9, 'Set', 0, "
                     "'[{\"tmdb_id\": 1, \"title\": \"One\", \"year\": 2001}, {\"tmdb_id\": 2, \"title\": \"Two\", \"year\": 2002}]')")
    app_conn.execute("INSERT INTO radarr_movies (id, title, year, tmdb_id, monitored, is_available, has_file) VALUES "
                     "(1, 'One', 2001, 1, 1, 1, 1), (3, 'Three', 2003, 3, 1, 1, 0)")
    app_conn.execute("INSERT INTO sonarr_series (id, title, tvdb_id, tmdb_id, status, seasons) VALUES (4, 'Gappy', 44, 444, 'ended', '[]')")
    app_conn.execute("INSERT INTO sonarr_missing (series_id, season, episode) VALUES (4, 1, 2)")
    page = lambda lst: logged_in.get(f"/insights/collection?list={lst}").data.decode()  # noqa: E731
    assert "/film/2" not in page("collections")
    settings.set(app_conn, "boxoffice.url", "http://bo.test")
    assert "http://bo.test/film/2" in page("collections") and "http://bo.test/film/1" not in page("collections")
    assert "http://bo.test/film/3" in page("missing_films") and "http://bo.test/tv/444" in page("gaps")
