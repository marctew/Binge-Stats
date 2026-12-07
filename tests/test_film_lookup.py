"""GET /api/v1/films/lookup and films.lookup (docs/specs/film-lookup.md): has this person seen this film."""
import pytest

from bingestats.services import api_tokens, films, settings

NOW = 1_800_000_000
D = 86400
MARC, SARAH = 5342218, 77


def film(c, rk, title, year, guid, lib=1, present=1):
    c.execute("INSERT INTO media_items (rating_key, server_id, library_id, type, guid, title, year, is_present) "
              "VALUES (?, 1, ?, 'movie', ?, ?, ?, ?)", (rk, lib, guid, title, year, present))


def play(c, user, rk, guid, title, t, watched=1, pct=95, year=None):
    c.execute("INSERT INTO plays (server_id, user_id, started_at, stopped_at, play_s, media_type, title, guid, rating_key, "
              "watched, percent_complete, year) VALUES (1, ?, ?, ?, 6000, 'movie', ?, ?, ?, ?, ?, ?)",
              (user, t, t + 6000, title, guid, rk, watched, pct, year))


def flag(c, user, rk, views, t):
    c.execute("INSERT INTO plex_watched (user_id, rating_key, media_type, view_count, last_viewed_at, synced_at) "
              "VALUES (?, ?, 'movie', ?, ?, ?)", (user, rk, views, t, NOW))


def build(c):
    c.execute("INSERT OR IGNORE INTO servers (id, machine_id, name) VALUES (1, 'm', 'Plex')")
    c.execute("INSERT INTO users (id, username, friendly_name, is_owner, share_salt) VALUES (?, 'mltew', 'Marc', 1, 's')", (MARC,))
    c.execute("INSERT INTO users (id, username, friendly_name, share_salt) VALUES (?, 'sarah', 'Sarah T', 's')", (SARAH,))
    c.execute("INSERT INTO libraries (id, server_id, name, type, is_active) VALUES (1, 1, 'Films', 'movie', 1)")
    c.execute("INSERT INTO libraries (id, server_id, name, type, is_active) VALUES (2, 1, 'Films 4K', 'movie', 1)")
    film(c, 1, "Heat", 1995, "plex://movie/heat")
    film(c, 2, "Heat", 1995, "plex://movie/heat", lib=2)                 # the 4K copy: same film
    film(c, 3, "The Heat", 2013, "plex://movie/theheat")
    film(c, 4, "Heathers", 1989, "plex://movie/heathers")
    film(c, 5, "Dune", 2021, "plex://movie/dune")
    film(c, 6, "Old Gone", 2000, "plex://movie/gone", present=0)
    play(c, MARC, 1, "plex://movie/heat", "Heat", NOW - 30 * D)                       # watched once
    play(c, MARC, 2, "plex://movie/heat", "Heat", NOW - 2 * D, watched=0, pct=40)      # rewatching, 40 %
    play(c, MARC, 6, "plex://movie/gone", "Old Gone", NOW - 400 * D, year=2000)        # since deleted
    flag(c, SARAH, 5, 2, NOW - 9 * D)                                                  # marked in Plex only
    return c


@pytest.fixture
def lib(conn):
    return build(conn)


def test_matching_and_one_film_per_guid(lib):
    hits = films.lookup(lib, "heat", None)
    assert [(m["title"], m["year"]) for m in hits] == [("Heat", 1995), ("The Heat", 2013), ("Heathers", 1989)]
    assert hits[0]["libraries"] == ["Films", "Films 4K"] and hits[0]["in_plex"] and hits[0]["rating_key"] == 1
    assert all(m["viewer"] is None for m in hits)
    assert [m["title"] for m in films.lookup(lib, "the heat", None)][:2] == ["The Heat", "Heat"]
    assert films.lookup(lib, "nothing like it", None) == []
    assert len(films.lookup(lib, "e", None, limit=99)) <= 10


def test_watched_rewatching_and_gone(lib):
    [heat] = [m for m in films.lookup(lib, "heat", MARC) if m["year"] == 1995]
    assert heat["viewer"] == {"watched": True, "times_watched": 1, "last_watched_at": NOW - 30 * D + 6000,
                              "marked_in_plex": False, "in_progress": True, "progress_pct": 40,
                              "last_played_at": NOW - 2 * D}
    [gone] = films.lookup(lib, "old gone", MARC)
    assert gone["in_plex"] is False and gone["rating_key"] is None and gone["viewer"]["watched"] is True
    [dune] = films.lookup(lib, "dune", MARC)
    assert dune["viewer"]["watched"] is False and dune["viewer"]["times_watched"] == 0


def test_plex_flags_count_for_that_person_only(lib):
    [dune] = films.lookup(lib, "dune", SARAH)
    assert dune["viewer"]["watched"] and dune["viewer"]["marked_in_plex"] and dune["viewer"]["times_watched"] == 2
    assert dune["viewer"]["last_watched_at"] == NOW - 9 * D and dune["viewer"]["in_progress"] is False
    assert films.lookup(lib, "dune", MARC)[0]["viewer"]["watched"] is False
    settings.set(lib, "plex.watched_sync", False)
    assert films.lookup(lib, "dune", SARAH)[0]["viewer"]["watched"] is False


def test_finished_after_last_play_isnt_in_progress(lib):
    play(lib, SARAH, 4, "plex://movie/heathers", "Heathers", NOW - 5 * D, watched=0, pct=30)
    play(lib, SARAH, 4, "plex://movie/heathers", "Heathers", NOW - 4 * D, watched=1, pct=97)
    [h] = films.lookup(lib, "heathers", SARAH)
    assert h["viewer"]["in_progress"] is False and h["viewer"]["times_watched"] == 1


@pytest.fixture
def api(app, app_conn):
    build(app_conn)
    ro = {"Authorization": f"Bearer {api_tokens.create(app_conn, 'steve', 'read')}"}
    return app.test_client(), ro


def test_route(api):
    c, ro = api
    assert c.get("/api/v1/films/lookup?q=heat").status_code == 401
    assert c.get("/api/v1/films/lookup?q=h", headers=ro).status_code == 400
    assert c.get("/api/v1/films/lookup?q=heat&user=nobody", headers=ro).status_code == 404
    body = c.get("/api/v1/films/lookup?q=dune&user=sarah%20t", headers=ro).get_json()
    assert body["user"]["id"] == SARAH and body["matches"][0]["viewer"]["watched"] is True
    anon = c.get("/api/v1/films/lookup?q=dune", headers=ro).get_json()
    assert anon["user"] is None and anon["matches"][0]["viewer"] is None
    assert c.get("/api/v1/films/lookup?q=zzzz", headers=ro).get_json()["matches"] == []
