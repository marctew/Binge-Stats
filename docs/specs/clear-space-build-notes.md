# Clear space: build notes (8 Dec 2026)

How `docs/specs/clear-space.md` was built, and the calls the spec left to the builder (its section 12).

## Binge Stats

- **Figures** come from `services/insights.py`: `_show_figures()` fills each show's `arrived_at`, `last_aired_at`, Sonarr status, per-season figures (`size_bytes`, `episode_files`, `files_bytes`, `last_aired_at`, `last_watched_at`) and `bytes_touched` / `share_watched` in the window. Find space (`services/clear_space.py`) builds on the same rows, so the panel and the tabs can't disagree.
- **The window** for Barely watched and `share_watched_12m` is `library.stale_months` (12 by default). The CSV column keeps the spec's name.
- **Episode files:** Plex lists a two-episode file as two episodes of the same size. A season's `episode_files` and `bytes` (what Box Office compares with Sonarr) count each size once per season. Sizes shown on the page are Plex's plain sum, as before.
- **They watched it:** "No", "Started" (under 10 % of the show's present episodes), else the share. Films: "Yes" or "No".
- **What Marc saw** is checked again on Delete: each row carries a signature (rating key, size, seasons). If the recomputed list differs (a sync or a play in between), nothing is queued and the page says to review again. Only ticked rows are sent.
- **One deletion at a time:** a second Delete while a `clear_space` job is queued or running is refused.
- **Shows being deleted** (a queued `clearances` row) are left out of Find space until they settle.
- **Following Box Office:** the job polls the batch every 5 s for up to 30 minutes. Anything still running after that is picked up by `boxoffice_sync`, which runs every 15 minutes while something is outstanding (and daily otherwise).
- **A restart mid-job:** the job fails (as every job does), and clearances that never got Box Office's answer are marked failed with a note to check Box Office's Batches page first, because the call may have reached it.
- **Settings:** the Box Office row (URL, masked write token, "Save and test") sits in the Sonarr, Radarr and SABnzbd card. Saving queues `boxoffice_sync`, which is the test: `GET /api/v1/meta` (must be Box Office, with `clear_space`), the token's scope (an empty `clear_space`: 400 means write, 403 read; nothing runs), then the requests. The "Who's who" map is saved as `boxoffice.user_map`; names without an entry fall back to a case-insensitive name match.

## Box Office

- **Background, one batch at a time.** The action answers straight away with the batch id; a thread works through the items, saving each result as it goes. `GET /api/v1/batches/<id>` (read, in `meta.queries`) gives the state and each item. `/healthz` lists `clear_space` as busy meanwhile, so `scripts/update.sh` waits.
- **Restart part-way:** at start-up an unfinished clear-space batch is finished, with items that never ran marked "nothing was touched" and one that was running marked with the step it reached.
- **Sonarr calls** (`clients/sonarr.py`): `GET /episode?seriesId=`, `GET /episodefile?seriesId=`, `PUT /episode/monitor` (`{"episodeIds", "monitored"}`, 500 at a time), `PUT /series/{id}`, `DELETE /episodefile/bulk` (`{"episodeFileIds"}`), and the existing `DELETE /series/{id}?deleteFiles=true`. To be checked against the live Sonarr v4 (`docs/verification.md`).
- **Migration 012** adds `batches.kind`, `done`, `failed` and `finished_at`.

## After a deletion (8 Dec 2026)

- **Plex** is told by Sonarr itself: its Connect → Plex Media Server entry has "Update library" on series delete and episode file delete, and Plex rescans the show's folder. Checked on the first trials: both whole shows were gone from Plex and Such Brave Girls had only S2 within minutes. Binge still writes nothing to Plex.
- **Binge** queues a library sync two minutes (`CLEARED_RESYNC_S`) after the last item was cleared, once per deletion (`schedule_due`), so the shows drop out of Library health and the rest of the app without waiting for the scheduled sync.
- **Box Office** forgets its copy of Sonarr's library as soon as a batch has deleted anything and reads Plex's again 90 seconds later.

## The list and the target (8 Dec 2026, after first use)

- Ticked rows come first, then the "target reached" line, then up to 20 unticked rows to swap in. A row Marc ticks counts first and the rest is filled from untouched rows in sort order, so ticking one from below moves it up and drops whatever is no longer needed below the line; unticking one moves it down and pulls the next one in.
- The target and the minimum size are read in the units the page shows sizes in (1 TB = 1024⁴ bytes, as `filesize`), so a 2 TB target reads "2.0 TB", not "1.8 TB".

## Protected shows (8 Dec 2026)

- **Protect** on a Find space row saves the show in `space_protected` (by rating key, with its title kept in case it leaves the library). A protected show is left out of every rule and every rule set: it never appears in the list and can't be queued for deletion (`queue` only takes rows the rules list).
- The **Protected** list folds away at the bottom of the panel, with each show's size and an Unprotect button. Both buttons re-render the list with the panel's current controls.
- The **Stale**, **Never watched** and **Barely watched** tabs have the same button (Protect / Protected) on each show, so a show can be protected without it being in Find space's list first; pressing it re-renders Find space's list above. Protection is Find space's alone: those tabs still list protected shows, since they report what isn't watched rather than what to delete.
