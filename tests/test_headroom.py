"""HeadRoom's conversions: the feed, matching its paths to Plex's, Collection and Transcodes, and Settings."""
import json

import pytest
import responses

from bingestats import db
from bingestats.arr.client import ArrError
from bingestats.plex import parse
from bingestats.services import collection, headroom, jobs, settings
from bingestats.worker import headroom as worker
from bingestats.worker import jobs_runner

HR = "http://headroom.test"
META = {"app": "headroom", "version": "1.2.0", "feeds": [{"name": "conversions"}]}


def conv(i, path, saved=10**9, state="converted", at="2026-12-20T10:00:00Z"):
    return {"id": str(i), "at": at, "meta": {"state": state, "path": path, "old_bytes": 3 * 10**9,
                                             "new_bytes": 3 * 10**9 - (saved or 0), "saved_bytes": saved}}


@pytest.fixture
def hr(conn):
    settings.set(conn, "headroom.url", HR)
    settings.set(conn, "headroom.token", "du_read")
    return conn


def test_the_key_ignores_case_extension_and_slashes():
    assert headroom.file_key("TV\\Show\\S01E01.MKV") == headroom.file_key("/tv/show/s01e01.mp4") == "tv/show/s01e01"
    assert headroom.file_key("Films/Dr. Strange/Dr. Strange") == "films/dr. strange/dr. strange"    # not an extension
    assert headroom.file_key("film.mkv") is None and headroom.file_key(None) is None


def test_a_file_matches_only_by_the_end_of_its_path(hr):
    hr.execute("INSERT INTO headroom_conversions VALUES ('1', 5, 'tv/show/s01e01', 3, 1, 2)")
    hr.execute("INSERT INTO headroom_conversions VALUES ('2', 9, 'tv/show/s01e01', 1, 0, 1)")      # done again
    done = headroom.Conversions(hr)
    assert done.saved("/media/TV/Show/S01E01.mkv") == 3 and done.saved("TV/Show/S01E01.mkv") == 3
    assert done.saved("/media/TV/Another Show/S01E01.mkv") is None and done.saved("/media/kids-tv/show/s01e01.mkv") is None
    assert headroom.summary(hr) == {"files": 1, "saved": 3}
    settings.set(hr, "headroom.token", "")                                    # disconnected: nothing is claimed
    assert not headroom.Conversions(hr) and headroom.summary(hr) is None


def test_what_to_search_headroom_for():
    assert headroom.search_for("/m/Films/Mission Impossible (1996)/Mission Impossible (1996).mkv") == "Mission Impossible (1996)"
    for p in ("/m/TV/Show A/Season 01/e1.mkv", "/m/TV/Show A/Specials/e1.mkv", "/m/TV/Show A/e1.mkv", "/m/TV/Show A/S1/e1.mkv"):
        assert headroom.search_for(p, whole_show=True) == "Show A", p
    assert headroom.search_for(None) is None


@responses.activate
def test_sync_reads_every_page_then_only_whats_new(hr):
    feed = f"{HR}/api/v1/feeds/conversions"
    responses.get(f"{HR}/api/v1/meta", json=META)
    responses.get(feed, json={"items": [conv(3, "TV/A/e2.mkv"), conv(2, "TV/A/e1.mkv", state="failed", saved=None)],
                              "next_cursor": "c1"})
    responses.get(feed, json={"items": [conv(1, "Films/B/B.mkv"), conv(0, None)], "next_cursor": None},
                  match=[responses.matchers.query_param_matcher({"limit": "100", "cursor": "c1"})])
    assert worker.run_sync(hr) == {"read": 2, "conversions": 2}
    assert [c.request.method for c in responses.calls] == ["GET"] * 3
    assert responses.calls[0].request.headers["Authorization"] == "Bearer du_read"
    assert settings.get(hr, "headroom.status")["ok"] is True
    responses.reset()
    responses.get(f"{HR}/api/v1/meta", json=META)
    responses.get(feed, json={"items": [conv(3, "TV/A/e2.mkv")], "next_cursor": None})
    assert worker.run_sync(hr) == {"read": 1, "conversions": 2}                # read again, not counted twice
    assert "since=2026-12-19T10%3A00%3A00Z" in responses.calls[1].request.url


@responses.activate
def test_a_wrong_app_or_token_is_said_so(hr):
    responses.get(f"{HR}/api/v1/meta", json={"app": "box-office"})
    with pytest.raises(ArrError):
        worker.run_sync(hr)
    assert settings.get(hr, "headroom.status")["error"] == "That address isn't HeadRoom"
    responses.reset()
    responses.get(f"{HR}/api/v1/meta", json={}, status=401)
    with pytest.raises(ArrError, match="turned the token down"):
        worker.run_sync(hr)


def test_the_worker_reads_it_every_six_hours(hr):
    jobs_runner.schedule_due(hr, now=1_800_000_000)
    kinds = [r[0] for r in hr.execute("SELECT kind FROM jobs")]
    assert "headroom_sync" in kinds
    hr.execute("DELETE FROM jobs")
    settings.set(hr, "headroom.last_sync_at", 1_800_000_000)
    jobs_runner.schedule_due(hr, now=1_800_000_000 + 5 * 3600)
    assert "headroom_sync" not in [r[0] for r in hr.execute("SELECT kind FROM jobs")]


def test_plex_gives_the_path_of_films_and_episodes():
    m = {"ratingKey": "1", "type": "movie", "Media": [{"videoCodec": "h264", "Part": [{"file": "/media/Films/A/A.mkv", "size": 9}]}]}
    assert parse.parse_library_item(m)["file_path"] == "/media/Films/A/A.mkv"
    assert parse.parse_library_item({**m, "type": "track"})["file_path"] is None
    assert parse.parse_library_item({"ratingKey": "2", "type": "show"})["file_path"] is None


def files(c):
    c.execute("INSERT INTO servers (id, machine_id, name) VALUES (1, 'm', 'Plex')")
    c.execute("INSERT INTO libraries (id, server_id, name, type) VALUES (1, 1, 'Films', 'movie'), (2, 1, 'TV', 'show')")
    c.execute("INSERT INTO media_items (rating_key, server_id, library_id, type, title) VALUES (10, 1, 2, 'show', 'Show A')")
    for rk, codec in ((11, "h264"), (12, "h264"), (13, "hevc")):
        c.execute("INSERT INTO media_items (rating_key, server_id, library_id, type, title, grandparent_rating_key, video_codec, "
                  "size_bytes, season_index, episode_index, file_path) VALUES (?, 1, 2, 'episode', 'E', 10, ?, 4000, 1, ?, ?)",
                  (rk, codec, rk - 10, f"/media/TV/Show A/Season 01/E{rk}.mkv"))
    for rk in (20, 21):
        c.execute("INSERT INTO media_items (rating_key, server_id, library_id, type, title, video_codec, size_bytes, file_path) "
                  "VALUES (?, 1, 1, 'movie', ?, 'h264', 10000, ?)", (rk, f"Film: {rk}", f"/media/Films/Film {rk}/Film {rk}.mkv"))
    for i, (path, saved) in enumerate((("tv/show a/season 01/e12", 500), ("tv/show a/season 01/e13", 700),
                                       ("films/film 20/film 20", 6000))):
        c.execute("INSERT INTO headroom_conversions VALUES (?, 1, ?, 1, 1, ?)", (str(i), path, saved))


def test_collection_marks_whats_converted_and_links_the_rest(logged_in, app_conn):
    settings.set(app_conn, "headroom.url", HR)
    settings.set(app_conn, "headroom.token", "du_read")
    settings.set(app_conn, "headroom.link_url", "https://headroom.example")
    files(app_conn)
    rows = {r["rating_key"]: r for r in collection.reencode(app_conn)}
    assert (rows[20]["converted"], rows[20]["saved"], rows[20]["saving"]) == (1, 6000, 0)     # Plex hasn't read it again yet
    assert (rows[21]["converted"], rows[21]["saving"]) == (0, 5000)
    assert (rows[10]["files"], rows[10]["converted"], rows[10]["saved"], rows[10]["saving"]) == (2, 2, 1200, 2000)
    body = logged_in.get("/insights/collection").data.decode()
    assert "Converted by HeadRoom" in body and "2 files converted by HeadRoom" in body
    assert "https://headroom.example/files?q=Film+21" in body and "q=Film+20" not in body and "q=Show+A" in body
    assert "HeadRoom has converted 3 files so far" in body


def test_nothing_about_headroom_without_it(logged_in, app_conn):
    files(app_conn)
    assert "HeadRoom" not in logged_in.get("/insights/collection").data.decode()


def test_paths_stay_out_of_the_api(logged_in, app_conn):
    files(app_conn)
    for url in ("/api/v1/items/20", "/api/v1/libraries/1"):
        r = logged_in.client.get(url)
        assert r.status_code == 200 and "/media/" not in json.dumps(r.json), url


def test_settings(logged_in, app_conn):
    r = logged_in.post("/settings/headroom", {"headroom.url": "headroom.test", "headroom.token": "t"})
    assert settings.get(app_conn, "headroom.url") == ""
    r = logged_in.post("/settings/headroom", {"headroom.url": HR + "/", "headroom.token": "du_read"})
    assert "/jobs/" in r.headers["Location"] and jobs.latest(app_conn, "headroom_sync")
    page = logged_in.get("/settings").data.decode()
    assert HR in page and "du_read" not in page
    logged_in.post("/settings/headroom", {"headroom.url": HR, "headroom.token": ""})         # blank keeps the token
    assert settings.get(app_conn, "headroom.token") == "du_read"
    logged_in.post("/settings/headroom", {"clear_headroom": "on"})
    assert not headroom.configured(app_conn)


def test_migration_19_keeps_the_library(tmp_path, monkeypatch):
    c = db.connect(tmp_path / "v18.db")
    old = db.MIGRATIONS
    monkeypatch.setattr(db, "MIGRATIONS", old[:18])
    monkeypatch.setattr(db, "LATEST", 18)
    db.migrate(c)
    c.execute("INSERT INTO servers (id, machine_id, name) VALUES (1, 'm', 'Plex')")
    c.execute("INSERT INTO media_items (rating_key, server_id, type, title) VALUES (5, 1, 'movie', 'Kept')")
    monkeypatch.setattr(db, "MIGRATIONS", old)
    monkeypatch.setattr(db, "LATEST", len(old))
    db.migrate(c)
    assert tuple(c.execute("SELECT title, file_path FROM media_items").fetchone()) == ("Kept", None)
    assert c.execute("SELECT COUNT(*) FROM headroom_conversions").fetchone()[0] == 0
