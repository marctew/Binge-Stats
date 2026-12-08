"""Clear space (docs/specs/clear-space.md): the Stale rule for shows, Barely watched, Requested by, Find space,
rule sets, the delete job against a faked Box Office, and the pages."""
import csv
import io
import json
import time

import pytest

from bingestats import db
from bingestats.services import clear_space, insights, jobs, settings, stats
from bingestats.worker import boxoffice as bo_worker

NOW = 1_800_000_000
DAY = 86400
MONTH = insights.MONTH_S
GB = 10 ** 9


def date(ts):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


class Lib:
    """Builds a small TV library: shows, seasons of episodes, plays, flags and Sonarr rows."""

    def __init__(self, c):
        self.c = c
        self.next_rk = 10_000
        c.execute("INSERT OR IGNORE INTO servers (id, machine_id, name, is_up) VALUES (1, 'm', 'Plex', 1)")
        c.execute("INSERT OR IGNORE INTO libraries (id, server_id, name, type) VALUES (5, 1, 'TV', 'show')")
        for uid, name in ((1, "Sam"), (2, "Dad")):
            c.execute("INSERT OR IGNORE INTO users (id, username, share_salt) VALUES (?, ?, 's')", (uid, name))

    def show(self, rk, title, *, tvdb=None, seasons=None, added=NOW - 800 * DAY, aired=NOW - 900 * DAY,
             size=10 * GB, sonarr=None, synced=NOW - 2 * DAY):
        """seasons: {season: episodes}; each episode `size` bytes, added `added`, aired `aired`."""
        self.c.execute("INSERT INTO media_items (rating_key, server_id, library_id, type, guid, title, year, added_at, "
                       "tvdb_id, synced_at) VALUES (?, 1, 5, 'show', ?, ?, 2001, ?, ?, ?)",
                       (rk, f"plex://show/{rk}", title, added, tvdb, synced))
        eps = {}
        for sn, count in (seasons or {1: 2}).items():
            srk = rk * 100 + sn
            for e in range(1, count + 1):
                erk = rk * 10_000 + sn * 100 + e
                self.c.execute(
                    "INSERT INTO media_items (rating_key, server_id, library_id, type, guid, title, parent_rating_key, "
                    "grandparent_rating_key, season_index, episode_index, added_at, originally_available_at, "
                    "size_bytes, synced_at) VALUES (?, 1, 5, 'episode', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (erk, f"plex://episode/{erk}", f"E{e}", srk, rk, sn, e, added, date(aired), size + e, synced))
                eps[(sn, e)] = erk
        if sonarr is not None:
            self.c.execute("INSERT INTO sonarr_series (id, title, tvdb_id, status, ended, added_at, previous_airing) "
                           "VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (sonarr.get("id", rk), title, tvdb, sonarr.get("status", "ended"),
                            int(sonarr.get("status", "ended") == "ended"), sonarr.get("added"),
                            sonarr.get("previous_airing")))
        return eps

    def play(self, user, show_rk, erk, at, season=1):
        self.c.execute("INSERT INTO plays (server_id, user_id, started_at, stopped_at, play_s, media_type, guid, "
                       "grandparent_guid, grandparent_rating_key, grandparent_title, title, rating_key, season_index, "
                       "decision, watched) VALUES (1, ?, ?, ?, 1800, 'episode', ?, ?, ?, 'S', 'E', ?, ?, "
                       "'direct_play', 1)",
                       (user, at, at + 1800, f"plex://episode/{erk}", f"plex://show/{show_rk}", show_rk, erk, season))

    def flag(self, user, erk, at):
        self.c.execute("INSERT INTO plex_watched (user_id, rating_key, guid, media_type, view_count, last_viewed_at, "
                       "synced_at) VALUES (?, ?, ?, 'episode', 1, ?, ?)", (user, erk, f"plex://episode/{erk}", at, at))


@pytest.fixture
def lib(conn):
    return Lib(conn)


def health(conn, **kw):
    return insights.library_health(conn, kind="show", now=NOW, **kw)


def titles(rows):
    return [r["title"] for r in rows]


# -- 1-4: the Stale rule -----------------------------------------------------------------

def test_an_upgrade_does_not_unstale_a_show(lib):
    # Sonarr added it long ago; Plex re-dated every file a month ago; aired and watched long ago.
    eps = lib.show(1, "24", tvdb=76290, added=NOW - 30 * DAY, sonarr={"added": NOW - 2000 * DAY})
    lib.play(1, 1, eps[(1, 1)], NOW - 700 * DAY)
    row = health(lib.c)["stale"][0]
    assert row["title"] == "24" and row["arrived_at"] == NOW - 2000 * DAY


def test_a_new_aired_episode_or_sonarr_airing_keeps_it_fresh(lib):
    lib.show(1, "Aired lately", aired=NOW - 60 * DAY, added=NOW - 800 * DAY)
    lib.show(2, "Sonarr says aired", tvdb=2, sonarr={"added": NOW - 900 * DAY, "previous_airing": NOW - 30 * DAY,
                                                     "status": "continuing"})
    lib.show(3, "Long gone", tvdb=3, sonarr={"added": NOW - 900 * DAY, "previous_airing": NOW - 800 * DAY})
    assert titles(health(lib.c)["stale"]) == ["Long gone"]


def test_no_sonarr_match_arrives_with_its_oldest_episode(lib):
    lib.show(1, "Unmatched", added=NOW - 800 * DAY)
    lib.c.execute("UPDATE media_items SET added_at = ? WHERE rating_key = 10001", (NOW - 10 * DAY,))  # one new file
    row = next(r for r in health(lib.c)["rows"] if r["title"] == "Unmatched")
    assert row["arrived_at"] == NOW - 800 * DAY and row["status"] is None and row["ended"] is True
    assert titles(health(lib.c)["stale"]) == ["Unmatched"]


def test_a_plex_flag_counts_as_watched(lib):
    eps = lib.show(1, "Flagged", seasons={1: 10})
    lib.flag(1, eps[(1, 1)], NOW - 10 * DAY)
    h = health(lib.c)
    assert h["stale"] == []
    row = h["rows"][0]
    assert row["bytes_touched"] == 10 * GB + 1 and row["share_watched"] == pytest.approx(0.1, abs=0.01)


# -- 5: Barely watched -------------------------------------------------------------------

def test_barely_watched_thresholds(lib):
    big = lib.show(1, "NCIS", seasons={1: 20})                 # 200 GB, one episode watched: 5%
    lib.play(1, 1, big[(1, 1)], NOW - 20 * DAY)
    mostly = lib.show(2, "Mostly watched", seasons={1: 20})    # 200 GB, 4 watched: 20%
    for e in range(1, 5):
        lib.play(1, 2, mostly[(1, e)], NOW - 20 * DAY)
    small = lib.show(3, "Small", seasons={1: 5})               # 50 GB: under 100 GB
    lib.play(1, 3, small[(1, 1)], NOW - 20 * DAY)
    lib.show(4, "Untouched", seasons={1: 20})                  # not watched at all in the window: not "barely"
    h = health(lib.c)
    assert titles(h["barely"]) == ["NCIS"]
    settings.set(lib.c, "library.barely_share", 0.25)
    assert titles(health(lib.c)["barely"]) == ["NCIS", "Mostly watched"]
    settings.set(lib.c, "library.barely_min_gb", 40)
    assert "Small" in titles(health(lib.c)["barely"])


# -- Requested by ------------------------------------------------------------------------

def _request(c, rid, tvdb, who, uid, at, via="person", kind="tv", tmdb=None):
    c.execute("INSERT INTO boxoffice_requests (id, kind, title, tvdb_id, tmdb_id, who, via, user_id, created_at, "
              "synced_at) VALUES (?, ?, 'T', ?, ?, ?, ?, ?, ?, ?)", (rid, kind, tvdb, tmdb, who, via, uid, at, NOW))


def _connect_boxoffice(c):
    settings.set(c, "boxoffice.url", "http://boxoffice.test")
    settings.set(c, "boxoffice.token", "box_write")


def test_requested_by_and_they_watched_it(lib):
    eps = lib.show(1, "Suits", tvdb=11, seasons={1: 10})
    lib.show(2, "Unrequested", tvdb=12)
    lib.show(3, "Docket's", tvdb=13)
    _request(lib.c, 1, 11, "Sam", 1, NOW - 400 * DAY)
    _request(lib.c, 2, 11, "Dad", 2, NOW - 300 * DAY)           # later: the earliest wins
    _request(lib.c, 3, 13, "Docket night shift", None, NOW - 100 * DAY, via="api")
    assert "requested_by" not in health(lib.c)["rows"][0]       # hidden without the connection
    _connect_boxoffice(lib.c)
    rows = {r["title"]: r for r in health(lib.c)["rows"]}
    assert rows["Suits"]["requested_by"] == "Sam" and rows["Suits"]["requester_watched"] == "No"
    assert rows["Unrequested"]["requested_by"] is None
    assert rows["Docket's"]["requested_by"] == "Docket night shift" and rows["Docket's"]["requester_watched"] is None
    lib.play(1, 1, eps[(1, 1)], NOW - 500 * DAY)
    assert {r["title"]: r for r in health(lib.c)["rows"]}["Suits"]["requester_watched"] == "10%"


# -- 14: the CSV keeps its columns -------------------------------------------------------

def test_csv_keeps_existing_columns_and_appends(lib):
    lib.show(1, "24", tvdb=76290, sonarr={"added": NOW - 2000 * DAY})
    body = insights.health_csv(health(lib.c)["stale"], stats.ZoneInfo("Europe/London"))
    header = next(csv.reader(io.StringIO(body)))
    assert header == ["title", "year", "type", "library", "size_gb", "added", "plays", "hours_watched", "gb_per_hour",
                      "last_played", "last_played_by", "last_aired", "share_watched_12m", "requested_by",
                      "requested_on", "requester_watched"]
    row = list(csv.DictReader(io.StringIO(body)))[0]
    assert row["added"] == date(NOW - 2000 * DAY) and row["last_aired"] == date(NOW - 900 * DAY)


# -- 6: Find space, whole shows -----------------------------------------------------------

def params(**kw):
    return clear_space.parse({**clear_space.DEFAULTS, "status": ["ended", "continuing"], "min_gb": 0,
                              "skip_new_episode": False, **kw})


def find(conn, **kw):
    unticked = kw.pop("unticked", ())
    chosen = kw.pop("chosen", None)
    return clear_space.find_space(conn, params(**kw), NOW, unticked=unticked, chosen=chosen)


def test_find_space_filters(lib):
    lib.show(1, "Ended big", tvdb=1, seasons={1: 30}, sonarr={})                                  # 300 GB
    lib.show(2, "Continuing", tvdb=2, seasons={1: 10}, sonarr={"status": "continuing"})            # 100 GB
    lib.show(3, "Watched", tvdb=3, seasons={1: 10}, sonarr={})
    lib.play(1, 3, 30101, NOW - 45 * DAY)
    lib.show(4, "Small", tvdb=4, seasons={1: 1}, sonarr={})                                        # 10 GB
    lib.show(5, "Aired lately", tvdb=5, seasons={1: 10}, aired=NOW - 30 * DAY, sonarr={"status": "continuing"})
    assert titles(find(lib.c, target_tb=0)["rows"]) == ["Ended big", "Continuing", "Aired lately", "Small"]
    assert titles(find(lib.c, target_tb=0, status=["ended"])["rows"]) == ["Ended big", "Small"]
    assert "Small" not in titles(find(lib.c, target_tb=0, min_gb=50)["rows"])
    on = titles(find(lib.c, target_tb=0, skip_new_episode=True, new_episode_months=12)["rows"])
    assert "Aired lately" not in on and "Continuing" in on
    assert "Watched" in titles(find(lib.c, target_tb=0, months=1)["rows"])


def test_find_space_sorts(lib):
    a = lib.show(1, "Watched long ago", tvdb=1, seasons={1: 5}, sonarr={})
    lib.play(1, 1, a[(1, 1)], NOW - 600 * DAY)
    lib.show(2, "Never, small", tvdb=2, seasons={1: 2}, sonarr={})
    lib.show(3, "Never, big", tvdb=3, seasons={1: 8}, sonarr={})
    b = lib.show(4, "Watched longer ago", tvdb=4, seasons={1: 3}, sonarr={})
    for e in (1, 2, 3):
        lib.play(1, 4, b[(1, e)], NOW - 900 * DAY)
    rows = lambda s: titles(find(lib.c, target_tb=0, sort=s)["rows"])  # noqa: E731
    assert rows("oldest") == ["Never, big", "Never, small", "Watched longer ago", "Watched long ago"]
    assert rows("biggest") == ["Never, big", "Watched long ago", "Watched longer ago", "Never, small"]
    # nothing here was watched in the window, so every share is 0 and size decides
    assert rows("least") == rows("biggest")
    assert rows("cost")[:2] == ["Never, big", "Never, small"]


def test_find_space_stops_at_the_target_with_twenty_more(lib):
    for i in range(1, 31):
        lib.show(i, f"Show {i:02d}", tvdb=i, seasons={1: 10}, size=10 * GB + i, sonarr={})          # ~100 GB each
    s = find(lib.c, target_tb=0.25, sort="biggest")
    assert s["line_after"] == 2 and s["reached"] and len(s["rows"]) == 3 + 20
    # only the rows up to the line are ticked; the twenty below are there to swap in
    assert [r["ticked"] for r in s["rows"]] == [True] * 3 + [False] * 20
    assert s["count"] == 3 and s["total_bytes"] == sum(r["size_bytes"] for r in s["rows"][:3])
    order = [r["rating_key"] for r in s["rows"]]
    # unticking a row moves it below the line and pulls the next one in
    s2 = find(lib.c, target_tb=0.25, sort="biggest", unticked=[order[0]])
    keys = [r["rating_key"] for r in s2["rows"]]
    assert keys[:3] == order[1:4] and s2["line_after"] == 2 and keys[3] == order[0] and not s2["rows"][3]["ticked"]
    assert s2["count"] == 3 and len(s2["rows"]) == 3 + 20


def test_a_row_ticked_below_the_line_moves_up_and_swaps_one_out(lib):
    for i in range(1, 31):
        lib.show(i, f"Show {i:02d}", tvdb=i, seasons={1: 10}, size=10 * GB + i, sonarr={})
    order = [r["rating_key"] for r in find(lib.c, target_tb=0.25, sort="biggest")["rows"]]
    extra = order[10]
    s = find(lib.c, target_tb=0.25, sort="biggest", chosen={extra: True})
    keys = [r["rating_key"] for r in s["rows"]]
    # it counts first, so the third untouched row is no longer needed and drops below the line
    assert keys[:3] == [order[0], order[1], extra] and s["line_after"] == 2 and s["count"] == 3
    assert keys[3] == order[2] and not s["rows"][3]["ticked"]
    # ticking more than the target needs keeps them all, and nothing untouched is ticked
    s = find(lib.c, target_tb=0.25, sort="biggest", chosen={order[10]: True, order[11]: True, order[12]: True})
    assert {r["rating_key"] for r in s["ticked"]} == {order[10], order[11], order[12]} and s["line_after"] == 2


def test_short_of_the_target_lists_everything(lib):
    lib.show(1, "Only one", tvdb=1, seasons={1: 10}, sonarr={})
    lib.show(2, "No Sonarr", seasons={1: 10})
    s = find(lib.c, target_tb=5, sort="biggest")
    assert not s["reached"] and s["line_after"] is None and s["count"] == 1 and len(s["rows"]) == 2


def test_target_is_in_the_units_sizes_are_shown_in(lib):
    assert clear_space.TB == 1024 ** 4 and clear_space.GB == 1024 ** 3


def test_no_target_pages_everything(lib):
    for i in range(1, 106):
        lib.show(i, f"S{i}", tvdb=i, seasons={1: 1}, sonarr={})
    s = find(lib.c, target_tb=0)
    assert s["matches"] == 105 and len(s["rows"]) == 100 and s["pages"] == 2
    assert len(clear_space.find_space(lib.c, params(target_tb=0), NOW, page=2)["rows"]) == 5


# -- 7: older seasons --------------------------------------------------------------------

def test_older_seasons_keeps_latest_skips_specials_and_recent_seasons(lib):
    eps = lib.show(1, "NCIS", tvdb=72108, seasons={0: 2, 1: 2, 2: 2, 3: 2, 4: 2}, sonarr={"status": "continuing"})
    lib.play(1, 1, eps[(4, 1)], NOW - 5 * DAY, season=4)          # the latest season is being watched
    lib.play(1, 1, eps[(3, 1)], NOW - 20 * DAY, season=3)         # and season 3, inside the window
    row = find(lib.c, target_tb=0, mode="seasons", keep_latest=1)["rows"][0]
    assert [s["season"] for s in row["seasons"]] == [1, 2] and row["season_label"] == "S1–2"
    assert row["then"] == "keep_following" and row["scope"] == "seasons"
    assert row["seasons"][0] == {"season": 1, "episode_files": 2, "bytes": 20 * GB + 3, "size_bytes": 20 * GB + 3}
    row = find(lib.c, target_tb=0, mode="seasons", keep_latest=3)["rows"]
    assert titles(row) == ["NCIS"] and [s["season"] for s in row[0]["seasons"]] == [1]
    assert find(lib.c, target_tb=0, mode="seasons", keep_latest=4)["rows"] == []


def test_a_multi_episode_file_counts_once(lib):
    lib.show(1, "Doubles", tvdb=9, seasons={1: 2, 2: 1}, sonarr={})
    lib.c.execute("UPDATE media_items SET size_bytes = 5 WHERE parent_rating_key = 101")
    row = find(lib.c, target_tb=0, mode="seasons")["rows"][0]
    assert row["seasons"][0]["episode_files"] == 1 and row["seasons"][0]["bytes"] == 5


# -- 8, 9: skips and unmatched shows -----------------------------------------------------

def test_skips(lib):
    lib.show(1, "Pinned", tvdb=1, sonarr={})
    lib.c.execute("INSERT INTO pins (user_id, tvdb_id, pinned_at) VALUES (2, 1, ?)", (NOW,))
    lib.show(2, "Requested", tvdb=2, sonarr={})
    _request(lib.c, 1, 2, "Sam", 1, NOW - 60 * DAY)
    lib.show(3, "Asked long ago", tvdb=3, sonarr={})
    _request(lib.c, 2, 3, "Sam", 1, NOW - 400 * DAY)
    _connect_boxoffice(lib.c)
    assert titles(find(lib.c, target_tb=0)["rows"]) == ["Asked long ago"]
    assert set(titles(find(lib.c, target_tb=0, skip_pinned=False, skip_requested=False)["rows"])) == \
        {"Pinned", "Requested", "Asked long ago"}
    assert "Requested" in titles(find(lib.c, target_tb=0, requested_months=1)["rows"])


def test_skip_watched_by_a_person(lib):
    # Dad is watching the latest season: its older seasons are on offer, unless Dad's watching counts as a skip.
    eps = lib.show(4, "Dad's", tvdb=4, seasons={1: 2, 2: 2}, sonarr={"status": "continuing"})
    lib.play(2, 4, eps[(2, 1)], NOW - 30 * DAY, season=2)
    assert titles(find(lib.c, target_tb=0, mode="seasons")["rows"]) == ["Dad's"]
    assert titles(find(lib.c, target_tb=0, mode="seasons", skip_watched_by=[1])["rows"]) == ["Dad's"]
    assert find(lib.c, target_tb=0, mode="seasons", skip_watched_by=[2])["rows"] == []


def test_shows_without_sonarr_are_listed_but_not_tickable(lib):
    lib.show(1, "Unmatched", seasons={1: 30})
    lib.show(2, "Matched", tvdb=2, sonarr={})
    s = find(lib.c, target_tb=0)
    row = next(r for r in s["rows"] if r["title"] == "Unmatched")
    assert not row["tickable"] and not row["ticked"] and "Sonarr" in row["why_not"]
    assert s["count"] == 1 and s["total_bytes"] == next(r for r in s["rows"] if r["title"] == "Matched")["size_bytes"]


def test_default_then(lib):
    lib.show(1, "Ended", tvdb=1, sonarr={})
    lib.show(2, "Running", tvdb=2, sonarr={"status": "continuing"})
    rows = {r["title"]: r for r in find(lib.c, target_tb=0)["rows"]}
    assert rows["Ended"]["then"] == "not_wanted" and rows["Running"]["then"] == "keep_following"
    rows = {r["title"]: r for r in find(lib.c, target_tb=0, default_then="keep_following")["rows"]}
    assert rows["Ended"]["then"] == "keep_following"


# -- 10: rule sets -----------------------------------------------------------------------

def test_rule_sets(conn):
    shipped = {r["name"]: r["params"] for r in clear_space.rule_sets(conn)}
    assert set(shipped) == {"Ended & forgotten", "Trim long runners"}
    assert shipped["Ended & forgotten"]["status"] == ["ended"] and shipped["Ended & forgotten"]["mode"] == "show"
    assert shipped["Ended & forgotten"]["default_then"] == "not_wanted" and shipped["Ended & forgotten"]["min_gb"] == 50
    trim = shipped["Trim long runners"]
    assert (trim["mode"], trim["months"], trim["min_gb"], trim["sort"], trim["default_then"]) == \
        ("seasons", 24, 100, "biggest", "keep_following")
    p = clear_space.parse({**trim, "months": 36})
    rid = clear_space.save_rule_set(conn, "Mine", p)
    assert clear_space.rule_set(conn, rid)["params"] == p
    clear_space.save_rule_set(conn, "Mine", {**p, "months": 6})       # same name: replaced
    assert clear_space.rule_set(conn, rid)["params"]["months"] == 6
    clear_space.delete_rule_set(conn, rid)
    assert clear_space.rule_set(conn, rid) is None
    with pytest.raises(clear_space.Refused):
        clear_space.save_rule_set(conn, "  ", p)


# -- 11: the delete job ------------------------------------------------------------------

class FakeBoxOffice:
    def __init__(self, outcome="done"):
        self.posts, self.reads, self.batches = [], 0, {}
        self.outcome = outcome
        self.fail_post = False

    def clear_space(self, body, key):
        from bingestats.arr.client import ArrError
        if self.fail_post:
            raise ArrError("Can't reach Box Office")
        self.posts.append((body, key))
        bid = len(self.posts) + 40
        self.batches[bid] = body
        return {"ok": True, "result": {"batch_id": bid, "url": f"http://bo/batches/{bid}"}}

    def batch(self, bid):
        self.reads += 1
        items = self.batches[bid]["items"]
        if self.reads == 1:
            return {"state": "running", "items": [{"status": "running"} for _ in items]}
        return {"state": "finished", "items": [{"status": self.outcome, "message": "ok", "freed_bytes": i["expected_bytes"]}
                                               for i in items]}


def _queue(lib, **kw):
    _connect_boxoffice(lib.c)
    p = params(target_tb=0, **kw)
    rows = clear_space.find_space(lib.c, p, NOW)["rows"]
    picks = {r["rating_key"]: r["then"] for r in rows if r["tickable"]}
    return clear_space.queue(lib.c, p, picks, {r["rating_key"]: r["sig"] for r in rows}, reason="Find space: test",
                             now=NOW), rows


def test_delete_job_sends_the_right_body_and_records_results(lib):
    lib.show(1, "24", tvdb=76290, seasons={1: 2}, sonarr={})
    lib.show(2, "NCIS", tvdb=72108, seasons={1: 2, 2: 2, 3: 1}, sonarr={"status": "continuing"})
    job_id, rows = _queue(lib)
    assert lib.c.execute("SELECT COUNT(*) FROM clearances WHERE status = 'queued'").fetchone()[0] == 2
    fake = FakeBoxOffice()
    job = jobs.get(lib.c, job_id)
    result = bo_worker.run_clear_space(lib.c, job, bo=fake, sleep=lambda s: None, clock=lambda: NOW)
    body, key = fake.posts[0]
    assert key == f"binge-job-{job_id}" and body["reason"] == "Find space: test"
    by = {i["tvdb_id"]: i for i in body["items"]}
    assert by[76290] == {"kind": "tv", "tvdb_id": 76290, "title": "24 (2001)", "scope": "show", "then": "not_wanted",
                         "expected_bytes": 20 * GB + 3}
    assert by[72108]["then"] == "keep_following" and by[72108]["scope"] == "show"
    assert result["done"] == 2 and result["freed_bytes"] == sum(i["expected_bytes"] for i in body["items"])
    rows = clear_space.cleared(lib.c)
    assert {r["status"] for r in rows} == {"done"} and rows[0]["batch_url"] == "http://bo/batches/41"
    assert all(r["cleared_at"] == NOW for r in rows)


def test_seasons_body_carries_file_counts_and_bytes(lib):
    lib.show(2, "NCIS", tvdb=72108, seasons={0: 1, 1: 2, 2: 2, 3: 1}, sonarr={"status": "continuing"})
    job_id, _rows = _queue(lib, mode="seasons")
    fake = FakeBoxOffice()
    bo_worker.run_clear_space(lib.c, jobs.get(lib.c, job_id), bo=fake, sleep=lambda s: None, clock=lambda: NOW)
    item = fake.posts[0][0]["items"][0]
    assert item["scope"] == "seasons" and item["then"] == "keep_following"
    assert item["seasons"] == [{"season": 1, "episode_files": 2, "bytes": 20 * GB + 3},
                               {"season": 2, "episode_files": 2, "bytes": 20 * GB + 3}]
    assert item["expected_bytes"] == 2 * (20 * GB + 3)


def test_retry_reuses_the_idempotency_key(lib):
    lib.show(1, "24", tvdb=76290, sonarr={})
    job_id, _rows = _queue(lib)
    fake = FakeBoxOffice()
    job = jobs.get(lib.c, job_id)
    bo_worker.run_clear_space(lib.c, job, bo=fake, sleep=lambda s: None, clock=lambda: NOW)
    bo_worker.run_clear_space(lib.c, job, bo=fake, sleep=lambda s: None, clock=lambda: NOW)
    assert [k for _b, k in fake.posts] == [f"binge-job-{job_id}"] * 2


def test_a_failed_send_fails_the_items(lib):
    lib.show(1, "24", tvdb=76290, sonarr={})
    job_id, _rows = _queue(lib)
    fake = FakeBoxOffice()
    fake.fail_post = True
    bo_worker.run_clear_space(lib.c, jobs.get(lib.c, job_id), bo=fake, sleep=lambda s: None, clock=lambda: NOW)
    r = clear_space.cleared(lib.c)[0]
    assert r["status"] == "failed" and "Not sent to Box Office" in r["message"]


def test_cleared_shows_hide_until_a_sync_finds_them_again(lib):
    lib.show(1, "24", tvdb=76290, sonarr={})
    lib.show(2, "NCIS", tvdb=72108, seasons={1: 2, 2: 2, 3: 1}, sonarr={"status": "continuing"})
    job_id, _rows = _queue(lib, mode="seasons")              # NCIS S1–2 only (24 has one season)
    assert titles(find(lib.c, target_tb=0)["rows"]) == ["24"]  # queued: out of the list meanwhile
    jobs.finish(lib.c, job_id, bo_worker.run_clear_space(lib.c, jobs.get(lib.c, job_id), bo=FakeBoxOffice(),
                                                         sleep=lambda s: None, clock=lambda: NOW))
    ncis = next(r for r in health(lib.c)["rows"] if r["title"] == "NCIS")
    assert list(ncis["seasons"]) == [3] and ncis["size_bytes"] == 10 * GB + 1
    job2, _ = _queue(lib)                                     # now the whole of 24 and what's left of NCIS
    bo_worker.run_clear_space(lib.c, jobs.get(lib.c, job2), bo=FakeBoxOffice(), sleep=lambda s: None,
                              clock=lambda: NOW)
    assert health(lib.c)["rows"] == []
    lib.c.execute("UPDATE media_items SET synced_at = ? WHERE grandparent_rating_key = 1", (NOW + 60,))
    assert titles(health(lib.c)["rows"]) == ["24"]           # a later sync still found the files


def test_queue_refuses_a_changed_list_and_a_second_deletion(lib):
    lib.show(1, "24", tvdb=76290, sonarr={})
    _connect_boxoffice(lib.c)
    p = params(target_tb=0)
    row = clear_space.find_space(lib.c, p, NOW)["rows"][0]
    with pytest.raises(clear_space.Refused, match="changed"):
        clear_space.queue(lib.c, p, {1: "not_wanted"}, {1: "1:999:1"}, reason="x", now=NOW)
    with pytest.raises(clear_space.Refused, match="changed"):
        clear_space.queue(lib.c, p, {99: "not_wanted"}, {}, reason="x", now=NOW)
    clear_space.queue(lib.c, p, {1: "not_wanted"}, {1: row["sig"]}, reason="x", now=NOW)
    lib.show(2, "Suits", tvdb=2, sonarr={})
    row2 = clear_space.find_space(lib.c, p, NOW)["rows"][0]
    with pytest.raises(clear_space.Refused, match="already running"):
        clear_space.queue(lib.c, p, {2: "not_wanted"}, {2: row2["sig"]}, reason="x", now=NOW)


def test_queue_needs_box_office(lib):
    lib.show(1, "24", tvdb=76290, sonarr={})
    p = params(target_tb=0)
    row = clear_space.find_space(lib.c, p, NOW)["rows"][0]
    with pytest.raises(clear_space.Refused, match="Box Office"):
        clear_space.queue(lib.c, p, {1: "not_wanted"}, {1: row["sig"]}, reason="x", now=NOW)


def test_follow_pending_settles_what_the_job_left_running(lib):
    lib.show(1, "24", tvdb=76290, sonarr={})
    job_id, _rows = _queue(lib)
    fake = FakeBoxOffice()
    clock = iter([NOW, NOW, NOW + 3600, NOW + 3600, NOW + 3600])
    res = bo_worker.run_clear_space(lib.c, jobs.get(lib.c, job_id), bo=fake, sleep=lambda s: None,
                                    clock=lambda: next(clock))
    assert res["running"] == 1                                 # gave up waiting
    jobs.finish(lib.c, job_id, res)
    assert bo_worker.follow_pending(lib.c, fake, NOW + 7200) == 1
    assert clear_space.cleared(lib.c)[0]["status"] == "done"


# -- 12: the requests sync and the people mapping ----------------------------------------

class FakeIndex:
    def requests_index(self, kind):
        return [{"id": 1, "kind": "tv", "title": "Suits", "tvdb_id": 11, "tmdb_id": 37680, "who": "sam", "via": "person",
                 "created_at": "2026-01-02T10:00:00Z"},
                {"id": 2, "kind": "film", "title": "Dune", "tmdb_id": 438631, "who": "Docket night shift", "via": "api",
                 "created_at": "2026-02-02T10:00:00Z"},
                {"id": 3, "kind": "tv", "title": "X", "tvdb_id": 5, "who": "Grandma", "via": "person",
                 "created_at": "2026-03-02T10:00:00Z"},
                {"id": 4, "kind": "music", "title": "Rumours", "who": "sam", "via": "person",
                 "created_at": "2026-03-02T10:00:00Z"}]


def test_requests_sync_and_people_mapping(lib):
    assert bo_worker.sync_requests(lib.c, FakeIndex(), NOW) == {"requests": 3, "people": 2}
    rows = {r["id"]: dict(r) for r in lib.c.execute("SELECT * FROM boxoffice_requests")}
    assert rows[1]["user_id"] == 1 and rows[1]["created_at"] == 1767348000     # "sam" matched Sam, any case
    assert rows[2]["user_id"] is None and rows[2]["via"] == "api"              # tokens never map
    assert rows[3]["user_id"] is None                                          # nobody called Grandma
    settings.set(lib.c, "boxoffice.user_map", {"Grandma": 2, "sam": None})
    bo_worker.sync_requests(lib.c, FakeIndex(), NOW)
    rows = {r["id"]: dict(r) for r in lib.c.execute("SELECT * FROM boxoffice_requests")}
    assert rows[3]["user_id"] == 2 and rows[1]["user_id"] is None


# -- 13: the migration -------------------------------------------------------------------

def test_protected_shows_are_never_listed(lib):
    lib.show(1, "Keep me", tvdb=1, seasons={1: 10}, sonarr={})
    lib.show(2, "Fair game", tvdb=2, seasons={1: 5}, sonarr={})
    assert titles(find(lib.c, target_tb=0)["rows"]) == ["Keep me", "Fair game"]
    clear_space.protect(lib.c, 1, now=NOW)
    clear_space.protect(lib.c, 1, now=NOW)                                  # twice is fine
    for kw in ({}, {"mode": "seasons", "keep_latest": 1}, {"sort": "biggest"}):
        assert "Keep me" not in titles(find(lib.c, target_tb=0, **kw)["rows"])
    [x] = clear_space.protected(lib.c)
    assert x["title"] == "Keep me" and x["is_present"] and x["size_bytes"] > 0 and x["created_at"] == NOW
    clear_space.unprotect(lib.c, 1)
    assert "Keep me" in titles(find(lib.c, target_tb=0)["rows"]) and clear_space.protected(lib.c) == []
    with pytest.raises(clear_space.Refused):
        clear_space.protect(lib.c, 999)


def test_a_protected_show_cannot_be_deleted(lib):
    lib.show(1, "Keep me", tvdb=1, seasons={1: 10}, sonarr={})
    _connect_boxoffice(lib.c)
    p = params(target_tb=0)
    [r] = clear_space.find_space(lib.c, p, NOW)["rows"]
    clear_space.protect(lib.c, 1, now=NOW)
    with pytest.raises(clear_space.Refused):
        clear_space.queue(lib.c, p, {1: "not_wanted"}, {1: r["sig"]}, reason="t", now=NOW)


def test_migration_adds_space_protected(tmp_path, monkeypatch):
    c = db.connect(tmp_path / "old.db")
    monkeypatch.setattr(db, "LATEST", 16)
    db.migrate(c)
    c.execute("INSERT INTO space_rules (name, params, created_at, updated_at) VALUES ('Mine', '{}', 1, 1)")
    monkeypatch.setattr(db, "LATEST", len(db.MIGRATIONS))
    assert db.migrate(c) == db.LATEST >= 17
    c.execute("INSERT INTO space_protected (rating_key, title, created_at) VALUES (1, 'T', 1)")
    assert c.execute("SELECT COUNT(*) FROM space_rules").fetchone()[0] == 3
    c.close()


def test_migration_upgrades_an_old_database(tmp_path, monkeypatch):
    c = db.connect(tmp_path / "old.db")
    monkeypatch.setattr(db, "LATEST", 15)
    db.migrate(c)
    c.execute("INSERT INTO users (id, username, share_salt) VALUES (1, 'sam', 's')")
    c.execute("INSERT INTO jobs (kind, created_at) VALUES ('backup', 1)")
    monkeypatch.setattr(db, "LATEST", len(db.MIGRATIONS))
    assert db.migrate(c) == db.LATEST >= 16
    assert c.execute("SELECT COUNT(*) FROM space_rules").fetchone()[0] == 2
    c.execute("INSERT INTO clearances (job_id, title, scope, then_, status, created_at) "
              "VALUES (1, 'T', 'show', 'not_wanted', 'queued', 1)")
    with pytest.raises(Exception):
        c.execute("INSERT INTO clearances (job_id, title, scope, then_, status, created_at) "
                  "VALUES (1, 'T', 'all', 'not_wanted', 'queued', 1)")
    c.execute("INSERT INTO boxoffice_requests (id, kind, via, user_id, created_at, synced_at) "
              "VALUES (1, 'tv', 'person', 1, 1, 1)")
    assert c.execute("SELECT username FROM users").fetchone()[0] == "sam"
    c.close()


# -- the pages ---------------------------------------------------------------------------

@pytest.fixture
def web(app_conn, logged_in):
    lib = Lib(app_conn)
    now = time.time()
    lib.show(1, "Twenty Four", tvdb=76290, seasons={1: 3}, added=now - 900 * DAY, aired=now - 900 * DAY,
             sonarr={"added": now - 900 * DAY})
    lib.show(2, "Unmatched Show", seasons={1: 2}, added=now - 900 * DAY, aired=now - 900 * DAY)
    _connect_boxoffice(app_conn)
    return logged_in


def _space_form(browser, **extra):
    page = browser.get("/insights/library-health?type=show").data.decode()
    assert "Find space" in page
    form = {"form": "1", "target_tb": "0", "months": "12", "min_gb": "0", "status": ["ended", "continuing"],
            "mode": "show", "keep_latest": "1", "sort": "oldest", "default_then": "auto", "skip_pinned": "1"}
    form.update(extra)
    return form


def test_page_panel_list_and_delete(web, app_conn):
    page = web.get("/insights/library-health?type=show").data.decode()
    assert "Find space" in page and "Twenty Four" in page and "Ended &amp; forgotten" in page
    assert "Barely watched" in page and "Cleared" in page and "Last new episode" in page
    r = web.post("/insights/library-health/find-space", _space_form(web))
    body = r.data.decode()
    assert r.status_code == 200 and "Twenty Four" in body and "Unmatched Show" in body
    assert "Not matched to Sonarr" in body and "Review and delete" in body
    sig = clear_space.find_space(app_conn, clear_space.parse({**clear_space.DEFAULTS, "target_tb": 0, "min_gb": 0}))[
        "rows"][0]["sig"]
    form = _space_form(web, shown=["1"], pick=["1"], then_1="not_wanted", sig_1=sig)
    review = web.post("/insights/library-health/find-space/review", form).data.decode()
    assert "Delete 1 show" in review and "Files are deleted" in review and "Twenty Four" in review
    r = web.post("/insights/library-health/find-space/delete", form)
    assert r.status_code == 302 and "tab=cleared" in r.headers["Location"]
    c = app_conn.execute("SELECT * FROM clearances").fetchone()
    assert c["title"] == "Twenty Four (2001)" and c["then_"] == "not_wanted" and c["status"] == "queued"
    job = jobs.latest(app_conn, "clear_space")
    assert job["status"] == "queued" and job["params"]["items"] == 1
    cleared = web.get("/insights/library-health?tab=cleared").data.decode()
    assert "Twenty Four" in cleared and "Working" in cleared
    csv_body = web.get("/insights/library-health.csv?tab=cleared").data.decode()
    assert csv_body.startswith("date,title,seasons") and "Twenty Four" in csv_body


def test_ticks_are_remembered_across_re_renders(web, app, app_conn):
    from bingestats.web import routes_insights
    with app.test_request_context(method="POST", data={
            "shown": ["1", "2"], "pick": ["2"], "was_1": "1", "set_1": "", "was_2": "0", "set_2": ""}):
        assert routes_insights._form_space(app_conn)[2] == {1: False, 2: True}      # both changed by Marc
    with app.test_request_context(method="POST", data={
            "shown": ["1", "2"], "pick": ["2"], "was_1": "0", "set_1": "off", "was_2": "1", "set_2": ""}):
        assert routes_insights._form_space(app_conn)[2] == {1: False}               # 2 untouched, follows the target
    body = web.post("/insights/library-health/find-space", _space_form(web)).data.decode()
    assert 'name="was_1" value="1"' in body and 'name="set_1" value=""' in body


def test_each_row_links_to_the_show_in_plex(web, app_conn):
    machine = app_conn.execute("SELECT machine_id FROM servers ORDER BY id LIMIT 1").fetchone()[0]
    body = web.post("/insights/library-health/find-space", _space_form(web)).data.decode()
    assert f"https://app.plex.tv/desktop/#!/server/{machine}/details?key=%2Flibrary%2Fmetadata%2F1" in body
    assert 'aria-label="Open Twenty Four in Plex"' in body
    app_conn.execute("UPDATE servers SET machine_id = NULL")
    assert "app.plex.tv" not in web.post("/insights/library-health/find-space", _space_form(web)).data.decode()


def test_protect_and_unprotect_from_the_panel(web, app_conn):
    body = web.post("/insights/library-health/find-space", _space_form(web)).data.decode()
    assert 'aria-label="Protect Twenty Four"' in body and "Protected (0)" in body and "Nothing protected" in body
    body = web.post("/insights/library-health/find-space/protect", _space_form(web, protect="1")).data.decode()
    assert "Protected (1)" in body and 'aria-label="Unprotect Twenty Four"' in body
    assert 'aria-label="Protect Twenty Four"' not in body                  # gone from the list itself
    assert app_conn.execute("SELECT title FROM space_protected").fetchone()[0] == "Twenty Four"
    assert "Protected (1)" in web.get("/insights/library-health?type=show").data.decode()
    body = web.post("/insights/library-health/find-space/protect", _space_form(web, unprotect="1")).data.decode()
    assert "Protected (0)" in body and 'aria-label="Protect Twenty Four"' in body
    r = web.post("/insights/library-health/find-space/protect", _space_form(web, protect="424242"))
    assert r.status_code == 200                                          # a show that's gone: nothing saved
    assert app_conn.execute("SELECT COUNT(*) FROM space_protected").fetchone()[0] == 0


def test_protect_from_the_stale_tab(web, app_conn):
    page = web.get("/insights/library-health?type=show&tab=stale").data.decode()
    assert 'aria-label="Protect Twenty Four"' in page
    assert 'aria-label="Protect' not in web.get("/insights/library-health?type=movie&tab=stale").data.decode()
    r = web.post("/insights/library-health/protect/1", {}, headers={"HX-Request": "true"})
    assert r.status_code == 200 and r.headers["HX-Trigger"] == "find-space-refresh"
    assert 'aria-label="Unprotect Twenty Four"' in r.data.decode() and 'aria-pressed="true"' in r.data.decode()
    assert app_conn.execute("SELECT COUNT(*) FROM space_protected").fetchone()[0] == 1
    page = web.get("/insights/library-health?type=show&tab=stale").data.decode()
    assert 'aria-label="Unprotect Twenty Four"' in page and "Protected (1)" in page
    r = web.post("/insights/library-health/protect/1", {"next": "/insights/library-health?tab=stale"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/insights/library-health?tab=stale")
    assert app_conn.execute("SELECT COUNT(*) FROM space_protected").fetchone()[0] == 0
    r = web.post("/insights/library-health/protect/1", {"next": "//evil.example"})
    assert "evil" not in r.headers["Location"]
    assert web.post("/insights/library-health/protect/424242", {}, headers={"HX-Request": "true"}).status_code == 404


def test_protect_on_never_and_barely_watched_but_not_cost(web, app_conn):
    assert 'aria-label="Protect Twenty Four"' in web.get("/insights/library-health?type=show&tab=never").data.decode()
    assert 'aria-label="Protect' not in web.get("/insights/library-health?type=show&tab=cost").data.decode()
    lib = Lib(app_conn)
    now = time.time()
    eps = lib.show(3, "Long Runner", tvdb=3, seasons={1: 20}, size=10 * GB, added=now - 900 * DAY,
                   aired=now - 900 * DAY, sonarr={"added": now - 900 * DAY})            # 200 GB, one episode watched
    app_conn.execute("INSERT OR IGNORE INTO users (id, username, share_salt) VALUES (1, 'sam', 's')")
    lib.play(1, 3, eps[(1, 1)], now - 30 * DAY)
    page = web.get("/insights/library-health?type=show&tab=barely").data.decode()
    assert "Long Runner" in page and 'aria-label="Protect Long Runner"' in page


def test_unticked_rows_are_not_deleted(web, app_conn):
    form = _space_form(web, shown=["1"], then_1="not_wanted", sig_1="x")
    r = web.post("/insights/library-health/find-space/delete", form)
    assert r.status_code == 302 and app_conn.execute("SELECT COUNT(*) FROM clearances").fetchone()[0] == 0


def test_rule_set_save_and_modified(web, app_conn):
    r = web.post("/insights/library-health/rules", _space_form(web, rule_name="My rules", months="30"))
    rid = app_conn.execute("SELECT id FROM space_rules WHERE name = 'My rules'").fetchone()[0]
    assert r.status_code == 302 and f"rule={rid}" in r.headers["Location"]
    assert 'value="30"' in web.get(f"/insights/library-health?type=show&rule={rid}").data.decode()
    body = web.post("/insights/library-health/find-space", _space_form(web, rule_id=str(rid), months="31")).data.decode()
    assert "modified" in body
    body = web.post("/insights/library-health/find-space", _space_form(web, rule_id=str(rid), months="30")).data.decode()
    assert "modified" not in body
    web.post(f"/insights/library-health/rules/{rid}/delete", {})
    assert app_conn.execute("SELECT COUNT(*) FROM space_rules WHERE id = ?", (rid,)).fetchone()[0] == 0


def test_films_view_has_no_panel(web):
    assert "Find space" not in web.get("/insights/library-health?type=movie").data.decode()


def test_settings_box_office_row_and_map(web, app_conn):
    page = web.get("/settings").data.decode()
    assert 'id="boxoffice"' in page and "box_write" not in page and "Saved – leave blank to keep" in page
    app_conn.execute("INSERT INTO boxoffice_requests (id, kind, who, via, created_at, synced_at) "
                     "VALUES (1, 'tv', 'Samantha', 'person', 1, 1)")
    assert "Samantha" in web.get("/settings").data.decode()
    r = web.post("/settings/boxoffice", {"boxoffice.url": "http://bo.test:8797", "boxoffice.token": "",
                                         "map:Samantha": "1"})
    assert r.status_code == 302 and "/jobs/" in r.headers["Location"]
    assert settings.get(app_conn, "boxoffice.token") == "box_write"
    assert settings.get(app_conn, "boxoffice.user_map") == {"Samantha": 1}
    assert jobs.latest(app_conn, "boxoffice_sync")["status"] == "queued"
    web.post("/settings/boxoffice", {"clear_boxoffice": "on"})
    assert settings.get(app_conn, "boxoffice.url") == "" and settings.get(app_conn, "boxoffice.token") == ""


def test_box_office_sync_checks_scope(conn):
    class Bo(FakeIndex):
        def __init__(self, write):
            self.write = write

        def meta(self):
            return {"app": "box-office", "version": "1.0", "actions": [{"name": "request"}, {"name": "clear_space"}]}

        def can_write(self):
            return self.write
    _connect_boxoffice(conn)
    assert bo_worker.run_sync(conn, now=NOW, bo=Bo(True))["write"] is True
    st = settings.get(conn, "boxoffice.status")
    assert st["ok"] and st["error"] is None and st["requests"] == 3
    bo_worker.run_sync(conn, now=NOW, bo=Bo(False))
    assert "write token" in settings.get(conn, "boxoffice.status")["error"]


def test_jobs_are_scheduled(conn):
    from bingestats.worker.jobs_runner import schedule_due
    _connect_boxoffice(conn)
    ids = schedule_due(conn, now=NOW)
    assert any(jobs.get(conn, i)["kind"] == "boxoffice_sync" for i in ids)


def test_a_deletion_queues_a_library_sync_once_plex_has_scanned(conn):
    from bingestats.worker.jobs_runner import CLEARED_RESYNC_S, schedule_due
    conn.execute("INSERT INTO servers (machine_id, name) VALUES ('m', 'Plex')")
    settings.set(conn, "plex.url", "http://plex:32400")
    settings.set(conn, "plex.token", "t")
    for k in ("library.last_sync_at", "users.last_sync_at"):
        settings.set(conn, k, NOW - 60)
    job = jobs.create(conn, "clear_space", {}, now=NOW - 30)
    conn.execute("INSERT INTO clearances (job_id, title, scope, then_, status, created_at, cleared_at) "
                 "VALUES (?, 'Twenty Four', 'show', 'not_wanted', 'done', ?, ?)", (job, NOW - 30, NOW - 10))

    def lib_syncs(now):
        return [i for i in schedule_due(conn, now=now) if jobs.get(conn, i)["kind"] == "library_sync"]
    assert lib_syncs(NOW) == []                                         # Plex is still scanning
    [jid] = lib_syncs(NOW - 10 + CLEARED_RESYNC_S)
    conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (jid,))
    settings.set(conn, "library.last_sync_at", NOW + CLEARED_RESYNC_S)  # that sync ran
    assert lib_syncs(NOW + CLEARED_RESYNC_S + 60) == []                 # once per deletion


def test_json_api_still_serialises(web, app, app_conn):
    from bingestats.services import api_tokens
    h = {"Authorization": f"Bearer {api_tokens.create(app_conn, 'ha', 'read')}"}
    d = app.test_client().get("/api/v1/insights/library-health?type=show", headers=h).get_json()
    assert d["stale"][0]["title"] == "Twenty Four" and "barely" in d and "cleared" not in d
    assert isinstance(d["stale"][0]["seasons"], list) and "_episode_users" not in d["stale"][0]
    json.dumps(d)
