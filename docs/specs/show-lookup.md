# Spec: show lookup endpoint (for Steve)

Status: **built 2026-12-07** (`services/shows.py` `lookup`, `GET /api/v1/shows/lookup`, `tests/test_show_lookup.py`). `plex-watched.md` was built alongside it, so the "Known limitation" below no longer applies: Plex's own flags count once the watched sync has run for that person.

**For:** Binge Stats. One new read-only API route and one service function. No schema change, no worker change.

## Why

Steve (the Alexa voice front end) needs to answer, for **one named show** and **one Plex user**:

- "Have I got any new episodes of Mobland?" / "Do I have any unwatched Mobland?" / "Are there new episodes of Mobland?"
- "When's the next episode of Mobland?"

Today the API only answers these for **pinned** shows (`/pins/next`, `/pins/ready`). Steve has to work for any show in Plex or Sonarr, pinned or not. Everything it needs is already in the DB and in existing service code, so this is plumbing.

Steve maps the speaker's voice to a Plex username (Marc → `mltew`, Sarah → `sarah`) and passes it. It holds a **read** token.

## The route

```
GET /api/v1/shows/lookup?q=<spoken title>&user=<plex username>
GET /api/v1/shows/lookup?q=<spoken title>&user_id=<plex user id>
```

- `@require("read")`, in `bingestats/web/routes_api.py` beside the `/pins/*` routes. It uses the same old-style error shape (`{"error":{"code","message"}}`) as its neighbours. The route stays thin; the logic goes in a service.
- `q` is required, 2–100 characters after trimming. Otherwise return 400 `bad_request`.
- The user comes from `user_id` (int) or `user`. `user` is matched case-insensitively against `users.username`, then `users.friendly_name`.
  - **Do not use `pin_api.resolve_user` or `_pin_user`.** Both fall back to the owner.
  - **Neither given:** no per-user block (see below), and not the owner either. Steve sends no user when it doesn't recognise the voice, and must never get someone else's watch state.
  - **Given but unknown:** 404 `not_found`, "No such user".
- Add it to `docs/API.md`, and to `/meta` if the old-style routes are listed there.

## Matching

Add `lookup(conn, q, user_id, now=None, limit=5)` to `services/shows.py`.

- **Candidates:** `pins._shows(conn)` (Plex and Sonarr shows merged by TVDB id). Reuse it; don't write another merge.
  - Note: `_shows` leaves out Plex shows that have no `tvdb_id`, meaning unmatched or matched by another agent only. They can't be found here. That's acceptable, but say so in `docs/API.md`.
- **Normalise both sides:** lowercase, `&` → `and`, drop a leading "the ", then remove everything that isn't a letter or digit. So spoken "mob land" matches "MobLand", and "law and order" matches "Law & Order".
- **Rank:** exact normalised match first, then starts-with, then contains.
  - Break ties by the user's most recent play (`viewing()[tvdb]["last"]`), then by title. With no user, break ties by title only.
  - Return at most `limit` (default 5, max 10).
- No fuzzy or phonetic matching for now. Zero hits returns `{"matches": []}` with 200.

## Response

```json
{
  "q": "mobland",
  "user": {"id": 5342218, "username": "mltew", "friendly_name": "Marc"},
  "matches": [
    {
      "tvdb_id": 449151,
      "title": "MobLand",
      "year": 2025,
      "in_plex": true,
      "in_sonarr": true,
      "status": "continuing",
      "next_airing": {
        "code": "S02E06", "title": "…", "air_at": 1765738800,
        "air_local": "2026-12-14T21:00:00+00:00", "has_file": false
      },
      "last_aired": {
        "code": "S02E05", "title": "…", "air_at": 1765134000,
        "air_local": "2026-12-07T21:00:00+00:00", "has_file": true, "in_plex": true
      },
      "outlook": "airing", "outlook_label": "Airing",
      "aired_not_in_plex": 0,
      "viewer": {
        "started": true,
        "watched": 12,
        "in_plex": 14,
        "unwatched": 2,
        "next_up": {"code": "S02E04", "title": "…"},
        "last_played_at": 1764961200
      }
    }
  ]
}
```

### Field notes

- **`user`, `viewer`:** `user` is `null` and every `viewer` is `null` when no user was given.
- **`in_plex`:** the `_shows` entry has a `rating_key`, meaning there's a present `media_items` show row. **`in_sonarr`:** the entry has a `series_id`.
- **`status`:** Sonarr's series status, or `null` if the show isn't in Sonarr.
- **`next_airing`**, the first of these that exists:
  1. the first `sonarr_episodes` row for the series with `air_at > now` and `season > 0`, with code and title;
  2. `outlook.for_shows(...)[tvdb]["next_at"]`, with `code`, `title` and `has_file` all `null`. That value is already Sonarr's `next_airing`, or TMDB's next date, so shows that aren't in Sonarr get a date too;
  3. otherwise `null`.

  For unpinned shows, `sonarr_episodes` only holds Sonarr's calendar window (−7 to +60 days, `arr_sync.CAL_BACK_D` / `CAL_AHEAD_D`). Pinned shows have every episode.
- **`last_aired`:**
  - Use the latest `sonarr_episodes` row with `air_at <= now` and `season > 0`, with `in_plex` taken from `pins._in_plex`.
  - If there's no row, fall back to `sonarr_series.previous_airing`, with code, title, `has_file` and `in_plex` all `null`. That covers unpinned shows whose last episode is more than 7 days old.
  - Otherwise `null`.
- **`outlook` / `outlook_label`:** from `outlook.for_shows(conn, ids, now)`, using its `outlook` and `label`. Shows that aren't in Sonarr still get TMDB's "returning / ended" view. A show with neither Sonarr nor TMDB data isn't in the result: return `null` for both. Steve uses this to choose between "nothing scheduled, it's ended" and "nothing scheduled yet".
- **`aired_not_in_plex`:** the count of `sonarr_episodes` rows for the series with `0 < air_at <= now`, `season > 0` and `monitored = 1` that aren't in Plex. It lets Steve say "one's aired but isn't downloaded yet". It's only reliable inside the calendar window. That's fine, because Steve only says this when the count is positive.
- **`air_local`:** ISO 8601 with offset, in `ui.timezone` (`pin_api._local`). Steve phrases the day itself ("tonight", "Sunday").
- **`viewer`:** from `pin_lists.progress(conn, user_id, ids)`, which already works for any show in Plex, pinned or not.
  - `watched` is `finished`, `in_plex` is `total`, and `started` is `started`.
  - `unwatched` is `len(waiting)`: the episodes in Plex after the furthest one watched. Earlier gaps don't count, which matches how `/pins/ready` counts. Before the user has started a show, `unwatched` equals `in_plex`. Steve should read `started` before it says "you've got 14 unwatched".
  - `next_up` is `waiting[0]` as `{code, title}`, or `null` when nothing is waiting.
  - `last_played_at` is `last`, or `null` when it's 0.
  - If the show isn't in Plex, `progress` returns nothing for it. Use `{"started": false, "watched": 0, "in_plex": 0, "unwatched": 0, "next_up": null, "last_played_at": null}`.

Make one `progress()` call, one `for_shows()` call, one `_in_plex()` call and one `sonarr_episodes` query for all the matches together, never one per match.

## Known limitation (until `plex-watched.md` lands)

Watched state comes only from plays Binge has recorded (`plays`), not from Plex's own view counts. A show watched before Binge was recording, or marked watched by hand in Plex, shows as unwatched. Steve accepts this for now. Add a one-line note in `docs/API.md` under the route. `plex-watched.md` fixes it inside `pin_lists.viewing()`, so this route needs no change. Remove the note when that spec ships.

## Tests

In `tests/`, using the existing fixture patterns:

1. **Matching.**
   - "mob land" matches "MobLand", and "law and order" matches "Law & Order".
   - A leading "the" is ignored.
   - Exact matches rank above starts-with, and starts-with ranks above contains.
   - The limit is respected and capped at 10.
   - Zero hits gives an empty list.
2. **Users.**
   - `user=mltew` works, and so does the friendly name, case-insensitively. `user_id` works too.
   - An unknown user gives 404.
   - No user gives `user: null` and `viewer: null`. It must not fall back to the owner, even when an owner exists.
3. **Viewer block for an unpinned show.**
   - Plays for some episodes give the right `watched`, `unwatched` and `next_up`.
   - A show that isn't in Plex gives the zero block.
4. **Airing fields.**
   - A future `sonarr_episodes` row becomes `next_airing` with a code.
   - With no future rows, it falls back to `for_shows` `next_at`, Sonarr's or TMDB's, with a `null` code.
   - With no past rows, `last_aired` falls back to `previous_airing`.
   - Specials are ignored.
   - `aired_not_in_plex` counts only monitored, aired episodes that are missing from Plex.
5. **Auth.** No token gives 401. A read token works.

## Out of scope

- Films. Steve answers "do we have this film?" from Box Office.
- Any write, any new table, any worker change, any UI.
- Fuzzy matching. Revisit if real voice logs show it's needed.
- Plex shows without a TVDB id.

## After it's deployed

Marc creates a **read** token named `steve` in Binge Settings → API tokens. He puts it in `/opt/steve/.env` as `BINGESTATS_API_TOKEN` on LXC 997. Steve calls `http://192.168.4.57:8181/api/v1/shows/lookup` over the LAN.
