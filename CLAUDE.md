# Binge Stats

Self-hosted Plex monitoring and stats, a modern Tautulli replacement. Read DESIGN.md before changing behaviour (it records decisions already made) and SPEC.md for build detail. Build milestone by milestone (SPEC.md section 19).

## Layout

- `bingestats/` the app: Flask + plain `sqlite3` (schema and migrations in `bingestats/db.py`), Jinja + HTMX + Alpine + Tailwind, ECharts. No ORM, no JS framework, no Node.
- `bingestats/plex/` the only code that knows Plex's API shape. Everything else uses its dataclasses.
- `bingestats/arr/` the only code that knows Sonarr, Radarr, SABnzbd, Box Office and HeadRoom's APIs. Towards Sonarr, Radarr and SABnzbd: GET only, except `SabClient.move` (SABnzbd `mode=switch`, behind `sabnzbd.allow_moves`). Towards Box Office (`arr/boxoffice.py`): GET, plus the one `clear_space` action (Find space's deletions; Box Office does the Sonarr writes). Towards HeadRoom (`arr/headroom.py`): GET only. Never add another write call.
- `bingestats/tmdb/` the only code that knows TMDB's API. GET only.
- `bingestats/worker/` the only process that writes sessions, plays, library and user data, Plex's watched flags (`plex_watched`, `plex_user_tokens` status), Box Office's requests (`boxoffice_requests`), HeadRoom's conversions (`headroom_conversions`), deletion results (`clearances` status), and the API's events and webhook deliveries. The web process writes settings, rules, tokens, jobs, alert acknowledgements, the admin account (its password bumps `admin.generation`, ending other admin sessions), the login lockout (`login_lockout`), viewer logins, share salts, pins, pasted Plex user tokens, webhooks (Settings), Find space rule sets and protected shows (`space_rules`, `space_protected`), queued deletions (a `clear_space` job and its `clearances` rows), and the API's idempotency keys and action log (`api_idempotency`, `api_audit`) only; the worker prunes those two.
- `bingestats/services/` all business operations. UI routes and the REST API both call these; routes stay thin.
- `docker/` Dockerfile and compose. `scripts/build-css.sh` for local CSS builds.

## Rules

- Plex only. SQLite only. Don't add Jellyfin/Emby or another database.
- One admin, plus viewer logins that see only their own data (`web/routes_me.py`, gated in `web/auth.py`). Both sign in through one lockout (APP-STANDARD 4: 5 wrong in 15 minutes per address, `CF-Connecting-IP` through the tunnel, or per username, locks 15 minutes), kept in SQLite because the web runs two gunicorn workers, and counted before the password is checked (`lockout.begin`), so guesses sent at once can't slip past it. `/setup` only answers at home, never through the tunnel. Every page gets `du_web.security_headers` (a Design Uniformity file: don't edit it); display pages set their own policy, because other apps show them in a frame. The admin, and only the admin, can also sign in with Pocket ID (optional; `du_auth.py`, APP-STANDARD 14, as a single-password app: linked subjects in the `auth.sso_subs` setting, `services/sso.py`), configured by `BINGE_OIDC_*` in `/etc/binge-stats.env` (`docker/binge-stats.env.example`). The admin's password always stays; viewers sign in with passwords only. Exception to APP-STANDARD 14: Binge's shell is Tailwind, so the login button and Settings card are its own markup (`pages/login.html`, `pages/settings.html`) with the same forms as `sso_button.html`/`sso_card.html`, and those two partials aren't copied in. Viewer access is an allow-list: any new page is admin-only unless it's added to the `me` blueprint and scoped to `session["viewer"]`.
- Deleting (docs/specs/clear-space.md) is only ever a person pressing Delete in Find space: no schedules, no automatic deletes. Binge decides, Box Office deletes; Binge never writes to Sonarr.
- Ingest is polling `/status/sessions`; the websocket only nudges a poll. No Plex webhooks.
- Plex's own watched flags are read per user into `plex_watched` (`docs/specs/plex-watched.md`) and only answer "has this person watched it", through `services/watched.py`. They are never plays: watch time, history, binges, stats and Wrapped don't see them. Nothing is ever written to Plex.
- The Plex token never reaches the browser: images go through `/img/` (the UI) and `/api/v1/images/` (API readers and display pages).
- All timestamps are UTC epoch seconds; display in the `ui.timezone` setting.
- Long work runs as a row in `jobs`, picked up by the worker. Never do it in a request.
- Settings live in the `settings` table, read only through `services/settings.py`.
- UI follows the Design Uniformity spec (`C:/ClaudeCowork/Design Uniformity/DESIGN-SPEC.md` on Marc's PC). Its Tailwind preset and components (`bingestats/static/css/design/`), `design-card.js`, `scroll-fade.js` (the edge fade on sideways rows, spec 7.17), the design card partial, `du_flask.py`, `du_auth.py` (Pocket ID) and `docs/design/`, and for the outside API `du_api.py`, `templates/display/base.html`, the API tokens and Webhooks card partials and `scripts/check_api.py`, are copied in and committed by the design updater (`/etc/design-uniformity/binge-stats.toml` on the host): don't edit them here; change Design Uniformity and release it. `input.css` holds only Binge-specific additions.
- The outside API follows Design Uniformity's `docs/design/API-STANDARD.md` and is documented in full in `docs/API.md` (Binge's build plan and decisions: `docs/specs/api-standard.md`). Binge's own older `/api/v1` routes keep their paths, bodies and error shape. Never add an old-style route under `/api/v1/inbound/`: the standard keeps that path for inbound items (Docket and later apps). The shared part (`du_api.py`, the display shell, the two Settings cards, `check_api.py`) comes from Design Uniformity: change it there, not here.
- Built to `docs/design/APP-STANDARD.md`, as its exception: Binge stays in Docker and on Tailwind (section 1), but has `/healthz` (no login), `scripts/update.sh` (pull, rebuild, wait for health) and the Design system card in Settings.
- Reuse the Jinja component macros and the shared ECharts theme; no page-specific one-offs. Every chart and list needs an empty state. Pages must work at phone width.
- Front-end assets are pinned (version + sha256) in `bingestats/static/vendor/VERSIONS` and fetched at build time by `scripts/fetch-assets.sh`. No CDNs at runtime.
- Runtime data (`/data`, `*.db`, caches, config with secrets) stays out of the tracked tree.
- v2 items in DESIGN.md section 7 are not to be built yet, but must not be blocked.
- Anything marked "Verify against live" gets its findings written to `docs/verification.md`.

## Tests

`python -m pytest` from the repo root (install `requirements-dev.txt`). Add a test with every service, ingest or importer change. The poller takes an injected clock; drive it with `tests/fixtures/plex/*.json`. Schema changes need a migration in `bingestats/db.py` and a test that upgrades an old database.
