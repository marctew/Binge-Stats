# Spec: Plex watched state for every user

Status: **built 2026-12-07** (`worker/plex_watched.py`, `services/watched.py`, `services/plex_users.py`, Settings → Plex users, `tests/test_plex_watched.py`). The live checks are still to do: see `docs/verification.md`.

Changes from the plan below, made while building:
- **`users.plex_protected`** is stored alongside `plex_uuid`, so PIN-protected Home users go straight to "Needs token" without a failed switch call.
- **A library the user can't see** (403/404) is skipped. Any other failure fails that user for the run and keeps their last good rows, so a blip can't wipe them.
- **If Plex refuses the viewCount filter** (400), the sync reads the library whole. Unviewed items are always dropped client-side.
- **Library health's "stale"** also counts a flag's last-viewed time, as well as "never watched" excluding flagged items. Flagged items still have no hours, so "GB per hour" treats them as unwatched.
- **The web process also resets** a pasted token's `status` to `pending` when it saves or removes one.

## Why

Binge only knows something is watched if it saw the play: `plays.watched` is set by the poller once a play crosses `ingest.watched_pct`. Some watched state never reaches Binge:

- "Mark as watched" in Plex;
- anything watched before Tautulli or Binge was recording;
- plays on a server Binge wasn't polling.

So completion, abandoned, pins' Ready and Discover, "never watched", and Steve's `/shows/lookup` all treat those items as unwatched. Plex already holds the answer per user (`viewCount`, `lastViewedAt`). This spec reads it on a schedule for every user and merges it into "has this user watched X".

## Decisions

| Decision | Detail |
|---|---|
| **Still read-only** | Binge reads Plex's watched flags and never sets them. No mark watched or unwatched in Plex. DESIGN.md section 1 is unchanged. One plex.tv call is a POST (the Home user switch, below). It only returns a token and changes nothing in Plex. Record that in DESIGN.md beside the read-only rule. |
| **Flags are not plays** | Flags go in their own table, `plex_watched`. They never become rows in `plays`. They have no duration, device, stream or location, so watch time, play counts, history, binges, stats charts, Wrapped and notifications are unchanged. |
| **Only "is it watched" uses them** | Completion, abandoned, pins (Ready, Retire, Discover, next up), never watched, the item page's watchers, and `/shows/lookup`. See "Where it's used". |
| **All users** | The owner, Home users and shared users. Each user's flags are read with that user's own token, because the admin token only returns the admin's flags. |
| **Tokens: automatic first, pasted as a fallback** | Binge gets each user's token from plex.tv automatically where it can. The Settings card lets Marc paste a token for any user, which overrides the automatic one. That covers PIN-protected Home users and any user automatic lookup can't reach. |
| **Automatic tokens are never stored** | They're fetched at the start of each sync job and held in memory for that job only. Pasted tokens have to be stored. They get the same treatment as `plex.token`: never shown back, never logged, never returned by any API. |

## Getting a user's token

All of this lives in `bingestats/plex/` (`client.py` and `parse.py`). It's the only code that knows Plex's API.

Tokens are tried in this order for each active user:

1. **Pasted token**: `plex_user_tokens.token`, when present.
2. **Owner**: `plex.token`.
3. **Shared user**: `GET https://plex.tv/api/servers/{machineIdentifier}/shared_servers` with the owner token. It returns XML: `<SharedServer userID=… accessToken=…>`. Map by `userID`. One call covers every shared user.
4. **Home user (managed or Home member)**: `POST https://plex.tv/api/v2/home/users/{uuid}/switch` with the owner token. It returns that user's `authToken`. A user with a PIN needs `pin=`. Binge doesn't hold PINs, so it marks those users `needs_token` and Marc pastes one.

   `uuid` isn't stored yet. Add `users.plex_uuid` and fill it in `sync_users` from `/api/v2/home/users`.
5. Otherwise the user's status is `no_token`. Their earlier flags are kept, and the card shows them as stale.

**Verify against live:** the `shared_servers` response shape, whether the switch endpoint works with `X-Plex-Token` alone (v2 vs `/api/home/users/{id}/switch`), what a PIN-protected user returns, and whether a managed user's switched token is accepted by the server directly. Write the findings to `docs/verification.md`.

## Reading the flags

New job `plex_watched_sync` in `bingestats/worker/` (new module `plex_watched.py`). It's run by `jobs_runner.py`.

- **When:**
  - every `plex.watched_sync_h` hours (default 6, bounds 1–168);
  - once at the end of each `library_sync`, using `jobs.ensure`;
  - from "Sync now" on the Settings card.
- **Off switch:** `plex.watched_sync` (bool, default on). When it's off, the job doesn't run and the merge ignores `plex_watched`.
- **For each active user with a token**, for each active `show` and `movie` library:
  - page `/library/sections/{id}/all?type=4` (episodes) and `type=1` (movies) as that user, filtered to watched items only;
  - read `ratingKey`, `viewCount` and `lastViewedAt`.

  Filtering to watched only keeps it to a handful of pages per user, not the whole library.

  **Verify against live** which filter Plex honours: `unwatched=0`, `viewCount>>=1`, or the `viewCount>=1` form. Fall back to the full listing filtered client-side if none of them work.
- **Replacing rows:** each user's rows are replaced in one transaction per user (delete, then insert). Unmarking in Plex then clears the flag on the next run.
- **Failures:**
  - A user whose token fails (401) keeps their old rows and gets `status = 'failed'` with the error.
  - A pasted token that fails is kept until Marc removes it, so a Plex blip doesn't throw it away.
  - One user failing never fails the whole job.
- **Progress** goes through the usual job progress callback, per user.
- **Plex call limits (DESIGN.md section 3):** about (users × libraries × watched pages) GETs per run, plus one plex.tv call for shared users and one per Home user. Space the requests like `library_sync` does.
- **Writes:** the worker writes `plex_watched` and the status columns of `plex_user_tokens`. Add both to the worker's list of writes in CLAUDE.md and DESIGN.md section 3.

## Schema

Add a migration in `bingestats/db.py`, plus a test that upgrades an old database.

```sql
CREATE TABLE plex_watched (
  user_id INTEGER NOT NULL,
  rating_key INTEGER NOT NULL,
  guid TEXT,                         -- copied from media_items at sync, so merges by guid need no join
  media_type TEXT NOT NULL,          -- 'episode' | 'movie'
  view_count INTEGER NOT NULL,
  last_viewed_at INTEGER,            -- UTC epoch seconds
  synced_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, rating_key)
);
CREATE INDEX plex_watched_guid ON plex_watched(guid);

CREATE TABLE plex_user_tokens (
  user_id INTEGER PRIMARY KEY,
  token TEXT,                        -- pasted token only; NULL for automatic
  source TEXT NOT NULL DEFAULT 'auto' CHECK (source IN ('auto','manual')),
  method TEXT,                       -- 'owner' | 'shared' | 'home' | 'manual', as last used
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','ok','needs_token','no_token','failed')),
  error TEXT,
  watched_items INTEGER,             -- rows in plex_watched after the last good sync
  checked_at INTEGER, synced_at INTEGER
);

ALTER TABLE users ADD COLUMN plex_uuid TEXT;
```

- **Who writes:** the web process writes `plex_user_tokens.token` and `source`. The worker writes the rest.
- **Not deleted:** rows for deactivated users, or for items gone from the library, stay. Readers join on `media_items.is_present` and `users.is_active` where it matters.

## Where it's used

New `services/watched.py` is the one place the merge happens:

```python
def guids(conn, user_ids: list[int] | None = None, *, since: int | None = None) -> dict[int, set[str]]:
    """user id -> guids this person has watched: watched plays ∪ Plex's flags (when the sync is on)."""

def last_seen(conn, user_ids=None) -> dict[tuple[int, str], int]:
    """(user, show guid or tvdb) -> latest of last play started_at and Plex last_viewed_at."""
```

| Consumer | Change |
|---|---|
| `pin_lists.viewing()` | `watched` comes from `watched.guids()`. `last` is the later of the last play and `last_viewed_at`. `plays` and `seconds` stay plays only. This one change covers `progress()`, Ready, Retire, Discover, `pins.next_up`, the pins API, and Steve's `/shows/lookup`. Remove the "Known limitation" note from `docs/API.md` and `show-lookup.md`. |
| `completion.py` | `watched_guids` is the union. "No play for `abandoned.days`" uses `last_seen`, so a show Marc caught up on by marking it watched yesterday isn't abandoned. |
| `libraries.py`, never watched | No plays **and** no `plex_watched` row for any user. |
| `libraries.py`, item page watchers | Add users who have a flag but no play, shown with a "Marked watched in Plex" note and no play count or time. |
| `wrapped.py` | **Unchanged.** Wrapped is about what you watched that year, and a flag's `last_viewed_at` is when it was marked, not when it was watched. |
| Stats, history, binges, watch time, notifications, HA sensors (except pin counts, which come via `viewing()`) | Unchanged. |

Viewer pages (`/me/...`) get the change through the same services. A viewer only ever sees their own flags, because every function is already scoped by `user_id`.

## Settings: Plex users card

A new card on `/settings`, after the Plex server card, titled **Plex users**. Admin only. Use the existing Design Uniformity card, table and form macros; no one-off styles.

**Table:** one row per active user.

| Column | Shows |
|---|---|
| User | Avatar, friendly name, username |
| Token | `Owner`, `Automatic (shared)`, `Automatic (Home)`, `Pasted`, or `None` |
| Status | A badge: `OK`, `Needs token` (PIN-protected Home user), `No token`, `Failed`, or `Pending`. Hover shows `error`. |
| Watched in Plex | The `watched_items` count |
| Last synced | Relative time, in `ui.timezone` |
| Actions | **Paste token** (opens an inline form) and **Remove** (pasted tokens only; falls back to automatic) |

**Above the table:**
- the on/off toggle for `plex.watched_sync`;
- the interval (`plex.watched_sync_h`);
- **Sync now**, which queues a `plex_watched_sync` job and shows its progress like the other sync buttons.

**Pasting a token:**
- The field is a password input. It's never pre-filled, and a saved token shows only as `••••` plus the last 4 characters.
- On save, the web process checks it before storing it:
  1. `GET https://plex.tv/api/v2/user` with the token. The returned account id must equal this row's `user_id`, which catches pasting Sarah's token against Marc.
  2. `GET {plex.url}/library/sections` with the token must return 200, meaning this user can see the server.

  If either check fails, show the reason inline and store nothing. If both pass, save with `source = 'manual'` and `status = 'pending'`, and queue a `plex_watched_sync`.
- Help text under the form: how to find a user's token. Sign in to Plex Web as that user, open any item → ⋯ → Get Info → View XML, and copy `X-Plex-Token` from the URL. Link to Plex's support article on finding an authentication token.

**Routes:** these are new UI routes. They stay thin and go through a new `services/plex_users.py`:
- `POST /settings/plex-users/<int:user_id>/token` saves a pasted token;
- `POST /settings/plex-users/<int:user_id>/token/delete` removes it;
- `POST /settings/plex-users/sync` queues the job.

The `plex.watched_sync` and `plex.watched_sync_h` settings go through the existing `/settings` form.

**Secrets:**
- `plex_user_tokens.token` is never rendered, never logged, and never in any API response or webhook.
- `services/plex_users.py` exposes only `has_token`, `last4`, `method`, `status`, `error`, `watched_items` and the timestamps.
- Add the column to whatever redacts secrets from backups or exports, if anything does today. If backups carry `plex.token` as-is, they carry these too; note it in the backups section.

## Settings keys

Add to `services/settings.py` `DEFAULTS` and `BOUNDS`:

| Key | Default | Bounds |
|---|---|---|
| `plex.watched_sync` | `True` | |
| `plex.watched_sync_h` | `6` | 1–168 |

## Tests

1. **Token resolution:**
   - order (pasted > owner > shared > Home);
   - `shared_servers` parsed from a fixture;
   - a Home switch fixture gives a token;
   - a PIN-protected user gives `needs_token`;
   - a user with nothing gives `no_token`.
2. **Sync:**
   - a fixture of watched episodes and movies for two users gives the right `plex_watched` rows with guids;
   - a second run without an item removes it (unmarked);
   - a 401 for one user keeps their old rows, sets `failed`, and the other user still syncs;
   - turning `plex.watched_sync` off skips the job.
3. **Merge:**
   - `watched.guids` unions plays and flags;
   - with the sync off it's plays only;
   - one user's flags never show up for another user.
4. **Consumers:**
   - completion counts a flagged-only episode;
   - abandoned uses `last_viewed_at`;
   - `progress()` puts `next_up` after a flagged episode;
   - never watched excludes flagged items;
   - Wrapped is unchanged by flags;
   - `/shows/lookup` reflects a flag.
5. **Settings card:**
   - a pasted token whose plex.tv account id doesn't match is refused and not stored;
   - a good one is stored and queues a job;
   - the page HTML never contains the token;
   - Remove falls back to automatic.
6. **Migration:** an old database upgrades, and the new tables and `users.plex_uuid` exist.

## Out of scope

- Writing anything to Plex: no mark watched or unwatched.
- Partial progress (`viewOffset`). "Continue watching" stays from plays.
- Music. Tracks don't have meaningful `viewCount` use here.
- Storing Home user PINs.
- Backfilling `plays` from flags.
