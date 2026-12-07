# Spec: film lookup endpoint (for Steve)

Status: **built 2026-12-07** (`services/films.py`, `GET /api/v1/films/lookup`, `tests/test_film_lookup.py`). Reference: `docs/API.md` → Film lookup.

## Why

Steve answers "have I seen <film>?" for one person. Binge records every film play, and reads Plex's own watched flags for films (`plex-watched.md`). It had no read-token route that answers this by title, so Steve wrongly said Binge only tracks TV. Box Office still answers "do we have this film?" and handles requests. This route says whether a person has seen it, and whether it's in Plex now.

## Decisions

- **Same contract as `/shows/lookup`:** `q`, `user` / `user_id`, `limit`, the error shape, and no user meaning no viewer block. The route code is shared (`routes_api._lookup_args`).
- **Candidates:** films present in Plex, plus films anyone has a play of that have since left Plex (`in_plex: false`). Grouped by Plex guid, so copies in several libraries count once.
- **Watched:** watched plays ∪ Plex's flags, for that person only. `times_watched` is the higher of finished plays and Plex's `view_count`, never the sum, since Plex counts plays Binge saw too.
- **In progress:** the latest play is unfinished, started after the last finish, and has passed 0 %.
- **Tie-break on "the":** both lookups now put the title as said first when "the" is the only difference ("the heat" → *The Heat*, "order" → *Order*).

## Out of scope

- Radarr-only films (not in Plex, never played): that's Box Office's job.
- Fuzzy matching, and years in the spoken title ("Dune 2021"). Steve can pick between matches by `year`.
