# Clear space: find unwatched shows and delete them

Spec for **Binge Stats** (LXC 406, `/opt/binge-stats`) and **Box Office** (LXC 459, `/opt/boxoffice`). Written 8 Dec 2026. It replaces the earlier "Library health v2" draft. How it was built, and the builder's calls: `clear-space-build-notes.md`.

Each repo's `CLAUDE.md`, `DESIGN.md`/`SPEC.md` and Design Uniformity rules still apply. Where this spec changes a rule in them, it says so (section 9).

---

## 1. Intent

The TV library is 98.9 TB across 2,002 shows, and most of it isn't watched. Marc wants to:

1. **See** what's taking space and not being watched, accurately.
2. **Find a set amount of space** ("I need 2 TB") with rules he can change on the spot: unwatched for how long, how big, ended or not, oldest first or least watched first.
3. **Delete from Binge Stats** in one go: whole shows, or a show's older seasons. For each item he chooses whether Sonarr **keeps following** the show (new episodes only) or the show is **not wanted** (gone from Sonarr).

Deletes happen straight away: no grace period and no notice to other people ("my files, my rules"). This is a single-admin tool.

### Goals
- A Stale list that's right (today it misses about 2/3 of the unwatched space; section 3).
- A "Find space" panel: target size, adjustable rules, a running total, rule sets that can be saved.
- Delete whole shows or older seasons, with Keep following or Not wanted, carried out by Box Office.
- A record of every deletion: what, how big, which choice, when.

### Non-goals
- Films. The design leaves room for them (the Box Office action has a `kind`), but only TV is built now.
- Scheduled or automatic deletion. A person always presses the button.
- A grace period, "leaving soon" state or notifications to other users.
- An undo inside the apps. Deleted files are gone, apart from Sonarr's recycle bin (section 8).

### Anti-goals (a failure even if it works)
- **Sonarr downloads deleted episodes again.** Deleting a file whose episode is still monitored does exactly that. It must never happen (section 6.3).
- Something deleted that wasn't on the list Marc confirmed.
- Binge Stats writing to Sonarr directly.

---

## 2. Approaches considered

1. **Binge decides, Box Office deletes (chosen).** Binge holds the data, the rules, the Find space panel and the Delete button, and sends one `clear_space` action to Box Office. Box Office already has Sonarr write code (`clients/sonarr.py`: `remove_seasons`, `remove`, `remove_files`), write tokens, an action log and a Batches page. Sonarr writes stay in one app, and Binge's "GET-only towards the *arr apps" rule holds.
2. **Binge writes to Sonarr itself.** One less app in the chain, but it breaks Binge's rule, duplicates Box Office's Sonarr code, and leaves deletions out of Box Office's history. Rejected.
3. **Do it all in Box Office.** Box Office has no play history, so it would have to copy Binge's data. Rejected.

---

## 3. A: an accurate Stale rule (Binge, shows only)

### Why
`services/insights.py` → `library_health()` dated a show from `MAX(media_items.added_at)` over its episodes. Plex resets `added_at` whenever a file is replaced (upgrade, re-import, rescan). 300 shows have every episode dated 2025-12-31 and 177 have a batch in Nov 2026, so ended shows like 24, Suits and The Office (US) never counted as stale.

Live numbers, 12-month window:
- not watched by anyone (plays + Plex watched flags): 1,826 shows, 86.2 TB;
- Stale tab before this: 518 shows, 19.7 TB;
- with the rule below: **968 shows, 47.0 TB**;
- left out because a new episode aired in the window: 497 shows, 21.7 TB;
- arrived in the window, never watched: 361 shows, 17.5 TB (the Never watched tab covers these).

### Definitions (per show, `media_items` `type='show'`, `is_present=1`)
- **arrived_at**: `sonarr_series.added_at` (matched on `tvdb_id`; 1,965 of 2,002 match), else `MIN(added_at)` over present episodes. Never `MAX`.
- **last_aired_at**: the later of `MAX(originally_available_at)` over present episodes (a `YYYY-MM-DD` string, read as midnight UTC; set on 40,744 of 43,099 episodes) and `sonarr_series.previous_airing`. Don't use `sonarr_episodes`: it only holds pinned shows (178).
- **last_watched_at**: unchanged. The latest play or Plex watched flag (`_play_stats`).

A show is **stale** when `arrived_at`, `last_aired_at` and `last_watched_at` are all before the cutoff (or unknown/never). `cutoff = now - library.stale_months * MONTH_S`.

Films keep today's rule. **Never watched** uses `arrived_at` for shows.

### Per-season figures (needed by section 5)
For each season of a show (`media_items` episodes grouped by `parent_rating_key` / `season_index`):
- `size_bytes`, `episode_count`, `last_aired_at` (max air date), `last_watched_at` (latest play or flag on any of its episodes).

Season 0 (specials) belongs to the show, never to "older seasons". It goes only when the whole show goes.

### Columns and CSV
- Shows display **Arrived** and **Last new episode**; films keep **Added**.
- CSV: existing columns unchanged in name and order, with `added` = `arrived_at` for shows. Appended: `last_aired`, `share_watched_12m`, `requested_by`, `requested_on`, `requester_watched`.

---

## 4. B: the Barely watched tab and the Requested by column (Binge)

### Barely watched
A new tab: `"barely": "Barely watched"` in `TABS`.

- `bytes_touched_12m`: the size of distinct present episodes with a play or watched flag in the window.
- `share_watched_12m`: `bytes_touched_12m / size_bytes`.
- Listed when the show was watched at all in the window, `share < library.barely_share` (default `0.15`), and size ≥ `library.barely_min_gb` (default `100`).
- Ordered by unwatched bytes, biggest first.
- Today this would list NCIS (1.38 TB, 9%), Air Crash Investigation (0.64 TB, 0%) and The Tonight Show (0.54 TB, 0%).

### Requested by (from Box Office)
- **Box Office** gets a new read query: `GET /api/v1/requests/index?kind=tv|film|all&since=<iso>`, listed in `meta.queries`. It returns every request except `cancelled`, oldest first. Each item has `id`, `kind`, `title`, `year`, `tvdb_id`, `tmdb_id`, `imdb_id`, `seasons`, `state`, `who`, `who_user_id`, `via` (`person` | `api`) and `created_at`. The existing `feeds/requests` is a display feed: capped at 100, no cursor, no `tvdb_id`.
- **Binge**'s worker reads it daily with the arr sync into `boxoffice_requests` (migration below) and replaces the rows on each full read.
- **People mapping**: Box Office logins don't know Plex accounts. Binge's Settings get a small table mapping each Box Office name to a Binge user, pre-filled by a case-insensitive name match and saved as the setting `boxoffice.user_map`. `via='api'` rows show the token name (e.g. Docket's night shift) and never map.
- Columns on every tab: **Requested by** (name and date of the earliest request for the show, matched on `tvdb_id` then `tmdb_id`) and **They watched it** ("No", "Started", or the share of episodes; only for mapped requesters).
- With no Box Office connection set up, these columns are hidden.

---

## 5. C: Find space (Binge)

A panel at the top of Library health (TV), open by default. Rough sketch:

```
Find [ 2.0 ] TB
Unwatched for at least [ 12 ] months      Min size [ 100 ] GB
Shows: [x] ended  [ ] continuing          Delete: (•) whole show  ( ) older seasons, keep latest [ 1 ]
Skip:  [x] new episode in last [ 12 ] months  [x] pinned by anyone  [x] requested in the last [ 6 ] months  [ ] watched in window by: [people…]
Sort:  (•) oldest last watched  ( ) biggest  ( ) least watched (share)  ( ) worst GB per hour
Rule set: [ Ended & forgotten ▾ ]  [Save as…]  [Delete rule set]

→ 23 shows · 2.04 TB                                          [Review and delete…]
  ☑ 24 (2001)            0.85 TB  last watched never   ended   requested by —      Not wanted ▾
  ☑ Suits (2011)         0.53 TB  last watched 2024-11 ended   requested by Sam    Not wanted ▾
  ☑ NCIS — S1–S21        1.21 TB  S1–21 unwatched 3y   cont.   —                   Keep following ▾
  …
```

### Candidates
- **Whole-show mode:** a candidate is a show whose `last_watched_at` is before `now - months`, whose `arrived_at` is before that too, and whose size ≥ min size. Ended/continuing comes from `sonarr_series.status`; shows without a Sonarr match count as ended.
- **Older-seasons mode:** a candidate is the set of a show's seasons *other than* the latest N **present** seasons and season 0, where each season in the set has `last_watched_at` before the window and `last_aired_at` before the window. Its size is the sum of those seasons and must be ≥ min size. A show whose latest season is being watched can still give up its old seasons (the NCIS case). Rows read "NCIS — S1–S21".
- **Skip pinned:** a `pins` row for the show's `tvdb_id` by any user.
- **Skip requested in the last N months:** a `boxoffice_requests` row for the show newer than N months. Hidden without the Box Office connection.
- **Skip shows with a new episode in the last [N] months** (default on, N = the "unwatched" months): uses `last_aired_at` (section 3), so by default the panel agrees with the Stale rule. Turned off, it lets a still-airing, unwatched show give up its backlog with Keep following. *(Design call: a control rather than a fixed rule, since Marc wants every limit movable.)*
- **Skip watched by:** a play or flag by any chosen person in the window. Any show they've touched is left alone.
- Shows without a Sonarr match (37 today) are listed but **can't be ticked**: Box Office can only delete through Sonarr. The reason shows on hover.

### Sorting and the target
- Sort keys: `last_watched_at` ascending (never first, then biggest); `size_bytes` descending; `share_watched_12m` ascending (then biggest); GB per hour descending (never watched first, then biggest).
- The list is the sorted candidates taken until their running total reaches the target, plus 20 more rows below a "target reached" line so Marc can swap things. Unticking a row recalculates the total, and the line moves.
- Target 0 or empty means "show everything that matches" (paged, 100 at a time).

### What happens next, per row
Each row has a choice: **Keep following** or **Not wanted**.
- Default: **Not wanted** for ended shows in whole-show mode; **Keep following** for continuing shows and for older-seasons mode.
- A rule set stores the defaults too, alongside its filters.
- In older-seasons mode, "Not wanted" means "the deleted seasons are not wanted"; the show itself stays in Sonarr. Removing the whole show is whole-show mode.

### Rule sets
- Table `space_rules` (migration below): `id`, `name` (unique), `params` (JSON of every panel control), `created_at`, `updated_at`.
- Written by the web process, like settings. Picking a rule set fills the panel; changing a control after that shows "modified" next to its name until it's saved again.
- Shipped with two rule sets, created by the migration and editable:
  - "Ended & forgotten": ended only, 12 months, 50 GB, whole show, oldest first, Not wanted.
  - "Trim long runners": continuing, 24 months, 100 GB, older seasons keeping 1, biggest first, Keep following.

### Calculation
The panel's list comes from one service function (`services/clear_space.py`, `find_space(conn, params, now)`). It builds on the per-show and per-season figures from section 3 and stays well under a second on today's library. The panel posts its controls with HTMX and re-renders the list; there's no job, since nothing is written.

---

## 6. D: deleting

### 6.1 Flow in Binge
1. **Review and delete…** opens a confirm dialog: number of shows, total TB, a breakdown by Keep following / Not wanted, and the full list of titles (and seasons). One **Delete n shows (x TB)** button. No typing to confirm.
2. The web process writes a `jobs` row (`kind='clear_space'`) holding the exact items, plus a `clearances` row per item with `status='queued'`. The web process never calls Box Office itself (CLAUDE.md: long work runs as a job).
3. The worker picks up the job, calls Box Office's `clear_space` action (6.2) with an `Idempotency-Key` of `binge-job-<job id>`, and writes each item's result back to `clearances`.
4. Cleared items are hidden from every Library health list straight away (joined on `clearances` with `status='done'` and `cleared_at` after the item's last library sync). They come back only if the next library sync still finds the files present.
5. Results show in a **Cleared** tab on Library health: date, show, seasons, size, choice, result, and the Box Office batch link. A CSV like the other tabs.

### 6.2 Box Office: the `clear_space` action
`POST /api/v1/actions/clear_space`, **write** scope, `Idempotency-Key` honoured, listed in `meta.actions` with its body, to API-STANDARD 7.

Body:
```json
{
  "reason": "Find space: Ended & forgotten (2.0 TB)",
  "items": [
    {"kind": "tv", "tvdb_id": 76290, "scope": "show",
     "then": "not_wanted", "expected_bytes": 850000000000},
    {"kind": "tv", "tvdb_id": 72108, "scope": "seasons",
     "seasons": [{"season": 1, "episode_files": 22, "bytes": 61000000000}, ...],
     "then": "keep_following", "expected_bytes": 1210000000000}
  ]
}
```

- Up to 100 items. `kind` is `tv` only for now (`film` → 400 "not yet").
- It makes a **batch** (`batches` table, `label` = `reason`), so it shows on the Batches page with the token name and each item's outcome. **Undo is not offered** on clear-space batches; the page says why ("files are deleted").
- Box Office looks each show up in Sonarr by `tvdb_id`. Not found → that item fails "not in Sonarr"; the others go ahead.
- Box Office checks `expected_bytes` against the size Sonarr reports for that show or those seasons. If Sonarr's is more than 10% larger, the item fails "bigger than expected", so a stale list can't delete more than Marc saw.
- **Season numbers must agree.** Plex and Sonarr can number a show's seasons differently (DVD or absolute order, a different agent). For `scope: seasons`, Binge sends each season's episode-file count and bytes from Plex. For each season, Box Office compares them with Sonarr's: the file count must match exactly and the bytes must be within 10% **either way**. One mismatch fails the whole item with "season numbering differs between Plex and Sonarr", and nothing in it is touched. *(Design call: checking both counts and bytes, rather than mapping episode by episode, is enough to stop a wrong-season delete; a numbering mismatch just fails safe.)*
- Answer: per item, `status` (`done` | `failed`), `message`, `freed_bytes` (from Sonarr's sizes before deletion), and the batch id and URL.
- Box Office's existing processing pattern for batches decides whether this runs inline or in the background. If background, Binge's worker polls the batch until it finishes.

### 6.3 What Box Office does in Sonarr

The order matters: **unmonitor first, then delete files.** Otherwise Sonarr sees a monitored episode with no file and downloads it again.

| scope | then | Sonarr calls |
|---|---|---|
| `show` | `not_wanted` | `DELETE /api/v3/series/{id}?deleteFiles=true&addImportListExclusion=false`. Removes the show and its folder. There are no import lists, so no exclusion is needed, and Box Office will offer the show again if someone asks. |
| `show` | `keep_following` | 1) `PUT /api/v3/episode/monitor` `monitored=false` for every episode that has aired (air date in the past, or has a file). 2) `PUT /api/v3/series/{id}`: series `monitored=true`, `monitorNewItems="all"`, every season `monitored=false` **except the latest season, which stays monitored** so its episodes still to air are picked up. 3) `DELETE /api/v3/episodefile/bulk` for every episode file. |
| `seasons` | `keep_following` | 1) Unmonitor every episode in those seasons. 2) Set those seasons `monitored=false` (other seasons unchanged). 3) Bulk-delete those seasons' episode files. |
| `seasons` | `not_wanted` | The same as `seasons` + `keep_following`, then also set the series' `monitorNewItems="none"`. New seasons won't be added as wanted; the current latest season carries on as it is. |

- Why the latest season stays monitored: Sonarr adds new episodes of an unmonitored season as unmonitored, so unmonitoring the current season would stop a mid-season show being followed until its next season. `monitorNewItems` only covers whole new seasons. Episodes that haven't aired yet are left as they are. *(Design call: "Keep following" means every episode from now on, including the rest of the season currently airing. Confirm Sonarr behaves this way on the live v4 and record the result in `docs/verification.md`.)*
- Reuse and extend `clients/sonarr.py` (`remove_seasons`, `remove`, `remove_files`). Bulk calls where Sonarr has them.
- After each item, call `forget_library()` (or the narrower `_change`) so Box Office's cached library doesn't show the show as owned.
- If any step fails, stop that item and record which step. An item that failed after unmonitoring but before deleting is safe: nothing is downloaded again and nothing is lost.
- Plex: Sonarr's Plex connection already tells Plex about deleted files. Binge's next library sync marks them `is_present=0`.
- Box Office's own `requests` rows are left alone. The batch is the record of the deletion.

### 6.4 Box Office side, in short
- `boxoffice/api.py`: the `requests/index` query and the `clear_space` action.
- `boxoffice/batches.py`: a clear-space batch kind, with no Undo.
- `boxoffice/clients/sonarr.py`: the calls in 6.3.
- Tests for each of the four scope/then combinations against a faked Sonarr, asserting the **order** of calls (unmonitor before delete) and that the latest season stays monitored for whole-show Keep following, plus season-numbering mismatch (nothing touched), not-in-Sonarr, bigger-than-expected and the idempotency replay.
- Deploy: push from the PC, then `sudo scripts/update.sh --pull` on LXC 459.

---

## 7. Data changes

**Binge** (one migration, with an upgrade test as CLAUDE.md requires):

```sql
CREATE TABLE boxoffice_requests (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT, year INTEGER,
  tvdb_id INTEGER, tmdb_id INTEGER, imdb_id TEXT,
  who TEXT, via TEXT NOT NULL, user_id INTEGER REFERENCES users(id),
  created_at INTEGER NOT NULL, synced_at INTEGER NOT NULL
);
CREATE INDEX boxoffice_requests_tvdb ON boxoffice_requests(tvdb_id);
CREATE INDEX boxoffice_requests_tmdb ON boxoffice_requests(tmdb_id);

CREATE TABLE space_rules (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, params TEXT NOT NULL,
  created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
);

CREATE TABLE clearances (
  id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
  rating_key INTEGER, tvdb_id INTEGER, title TEXT NOT NULL,
  scope TEXT NOT NULL CHECK (scope IN ('show','seasons')), seasons TEXT,   -- JSON list
  then_ TEXT NOT NULL CHECK (then_ IN ('keep_following','not_wanted')),
  expected_bytes INTEGER, freed_bytes INTEGER,
  status TEXT NOT NULL CHECK (status IN ('queued','done','failed')), message TEXT,
  batch_url TEXT, created_at INTEGER NOT NULL, cleared_at INTEGER
);
```
Plus the two shipped rule sets as rows in `space_rules`.

New settings: `library.barely_share` (0.15) and `library.barely_min_gb` (100) in Settings → General; `boxoffice.url`, `boxoffice.token` (masked, **write** scope) and `boxoffice.user_map` on a Box Office row in the Sonarr/Radarr/SABnzbd card, with Save and test (`GET /api/v1/meta`; the test also checks the token is write scope).

**Box Office:** no schema change expected, unless the batch kind needs a column. If so, it's a new numbered migration.

---

## 8. Safety

- **Sonarr's recycle bin: recommended, not required.** It's in Sonarr → Settings → Media Management → Recycling Bin. Point it at a folder on the array and set cleanup to 14 days, which gives two weeks to pull files back by hand. Today's config looks unset; Claude only saw a backup, not the live config, so it hasn't been confirmed. If the recycle bin is off, the confirm dialog says "Files are deleted for good".
- The expected-size check (6.2) and the explicit list of ids and seasons mean only what Marc saw can go.
- The job, `clearances`, Box Office's batch and its action log are four records of every deletion.
- The Box Office token Binge holds is write scope. It's stored masked like the other keys and never reaches the browser.

---

## 9. Rule changes to make in the repos

- **Binge `CLAUDE.md`:**
  - `bingestats/arr/` gets a `BoxOfficeClient`. Reword the `arr/` line: still GET-only towards Sonarr, Radarr and SABnzbd (plus SABnzbd's `move`); towards Box Office, GET plus the one `clear_space` action.
  - The web process also writes `space_rules`.
  - The worker also writes `clearances` and `boxoffice_requests`.
  - Update SPEC.md's Library health section to match this document.
- **Box Office `SPEC.md`:** add `clear_space` to the API section and record the decision (section 14) that Box Office is the only app that removes things from Sonarr.

---

## 10. Tests (Binge)

1. An upgrade doesn't un-stale a show: `added_at` reset a month ago, aired and watched long ago → stale.
2. A new aired episode, present in the library, keeps it fresh. Sonarr `previous_airing` alone also keeps it fresh.
3. No Sonarr match → `arrived_at` from `MIN(added_at)`.
4. A Plex flag counts as watched, for stale and for barely watched.
5. Barely watched thresholds.
6. Find space, whole show: filters (including the new-episode skip on and off), each sort, stopping at the target, the +20 rows, and a recalculated total after unticking.
7. Find space, older seasons: keeps the latest N present seasons, excludes season 0, skips a season watched in the window but still offers older ones.
8. Skips: pinned, recently requested, watched by a chosen person.
9. Unmatched-to-Sonarr rows can't be ticked.
10. Rule sets: save, load, "modified", the two shipped ones.
11. The delete job: the right body to Box Office (faked), per-item results into `clearances`, the idempotency key reused on retry, and cleared rows hidden until a sync shows the files still present.
12. The Box Office requests sync and the people mapping.
13. The migration upgrades an old database.
14. The CSV keeps its existing columns.

## 11. Done when

- Stale shows about 950–1,000 shows (≈ 47 TB) on live data. Record the real figure in `docs/verification.md`.
- With target 2 TB and the "Ended & forgotten" rule set, the panel lists shows adding up to ≥ 2 TB, and the list changes as the controls change.
- A trial on one small ended show (Not wanted) and on one old season of a continuing show (Keep following) behaves as in 6.3. In Sonarr: the first show is gone; the season is unmonitored, its files are gone, and nothing has been searched for or grabbed after an hour. Plex drops both after its scan. Record the result in `docs/verification.md`.
- Box Office's Batches page shows both, with no Undo button.

## 12. Left to the builder
- Layout and styling of the panel and dialog within Design Uniformity (existing components only; must work at phone width).
- Whether Box Office runs the action inline or in the background (6.2).
- Jobs over 100 items: split them into several `clear_space` calls, each with its own idempotency key (`binge-job-<id>-<n>`).
- Exact Sonarr endpoint shapes for the bulk calls: check against the live Sonarr v4 API and note findings in `docs/verification.md`.
