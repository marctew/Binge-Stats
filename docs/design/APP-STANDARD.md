# App standard

How Marc's homelab apps are built, so every app is put together, run and updated the same way. `DESIGN-SPEC.md` covers how they look; this covers everything underneath.

**The reference app is The Back Room** (`marctew/backroom`, LXC 455). When this file and an app disagree, this file wins; when this file is silent, copy The Back Room.

## 1. The stack

| | Standard | Why |
|---|---|---|
| Language | Python 3 from the distro, with packages from `apt` where it has them | One toolchain to keep up to date. When an app needs packages `apt` lacks (or too old), it uses `.venv/` in the checkout, filled from `requirements.txt` by `scripts/update.sh`, as Vital Signs does. |
| Web | Flask, Jinja templates rendered on the server | Every app is Flask, except claude-ops (below). |
| Server | gunicorn, **one worker**, many threads (`--threads 32`) | Apps keep jobs and caches in memory, so there must be one process. Threads let video streams and slow requests run side by side. |
| Process | a systemd service, one app per LXC | Restarts, logs and start-up order come free. |
| CSS | `static/design/uniform.css` plus the app's own `static/<app>.css` | No build step, so a design update is just files. |
| JS | Plain JavaScript files in `static/`; no framework, no bundler | Same reason. |
| Data | SQLite or JSON files in `/var/lib/<app>/` | No database server to run. |

**The exception is Binge Stats**, which other people install from GHCR. It stays in Docker and on Tailwind (`css/tailwind-components.css` maps Tailwind onto the same design), but the rest of this file still applies: `/healthz`, `scripts/update.sh`, the Settings card and the repo layout.

**claude-ops is the other exception.** It's the MCP server Claude operates the homelab through, so its security model comes first. Its MCP endpoint must stay on FastMCP, and its admin page is a small Starlette app in the same process, sharing its state. Both stay in Docker on LXC 995, which Claude can't reach; Marc reviews and deploys every change. Its page takes the look (DESIGN-SPEC 7.15 included) but none of the machinery: the shared CSS is copied in by hand and inlined into each page, so its CSP (inline styles and scripts only, nothing loaded from anywhere) never changes. There's no updater, no Design system card and no `scripts/update.sh`.

**Not allowed:** the Flask development server in production; more than one gunicorn worker; Node or a CSS build step (except Binge); CSS or JS written inside Python strings.

## 2. Layout

```
<repo>/
  <app>/                 the package: python3 -m <app> runs a development server
    __init__.py          imports every module (so their routes register), defines start_workers();
                         its docstring lists every setting
    web.py               app = Flask(__name__), secret key, session settings, template filters
    config.py            every setting, read from the environment
    health.py            /healthz
    auth.py              the login check and the login, logout and password routes
    <area>.py            one module per area of the app, each adding its own routes
    du_flask.py          copied in by the design updater; never edit it here (it also versions static links, 12)
    du_web.py            the same: the client's address, lockout, CSRF, next= and security headers (4)
    du_notify.py         the same, for an app that sends pushes (15)
    du_mqtt.py           the same, for an app that shows in Home Assistant (16)
    templates/           base.html plus one .html per page
    static/
      <app>.css          the app's own styles, on top of the design system
      <app>.js           script every page needs
      design/            copied in by the design updater; never edit it here
  wsgi.py                what gunicorn runs: imports app, calls start_workers()
  tools/                 command-line scripts the app runs or you run by hand
  scripts/update.sh      deploys this checkout (section 6)
  deploy/<service>.service           the systemd unit
  deploy/<service>.env.example       the template for the secrets file
  docs/design/           DESIGN-SPEC.md, this file and PWA-ICONS.md, copied in by the design updater
  README.md              what it is, a layout table, how to run it, what isn't in the repo
```

- **Modules import downwards** (`config` → `web` → shared logic → pages) and never in a loop. A module that needs something from a "higher" one means that something belongs lower.
- **One way to make the app per app.** Either one module-level `app` with plain endpoint names (The Back Room), or a `create_app()` factory with a blueprint per module (Vital Signs, whose tests build a fresh app each time). Don't convert one to the other.
- **A repo with more than one program** names each package after its program (Vital Signs has `server/` and `agent/`), and `wsgi.py` serves the web one.
- **Scripts:** a script a page loads is never imported by another. Its `?v=` address and the plain one count as two modules, so it runs twice and every press counts twice. What scripts share goes in `static/lib.js`, which only defines things and which no page loads. If it has to stay in the page's script, load that one by its plain address, `url_for("static", filename="app.js", v=none)`, in every template: it's then the same module as the import, and `no-cache` (12) keeps it fresh.
- **Templates are `.html` files**, so Jinja autoescapes them. Never `render_template_string` or a `DictLoader`.

## 3. Running

The unit, from The Back Room's `deploy/hmm-browser.service`:

```ini
[Unit]
Description=The Back Room media browser
After=network-online.target remote-fs.target
Wants=network-online.target

[Service]
Environment=HMM_PORT=8765                 # ordinary settings here
Environment=PYTHONUNBUFFERED=1            # print() reaches the journal straight away
EnvironmentFile=/etc/hmm-browser.env      # secrets: chmod 600 root
WorkingDirectory=/opt/hmm-browser
ExecStart=/usr/bin/gunicorn --workers 1 --threads 32 --bind 0.0.0.0:8765 --timeout 120 --graceful-timeout 20 --access-logfile - wsgi:app
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

| What | Where |
|---|---|
| Code (the git checkout) | `/opt/<app>` |
| Secrets | `/etc/<app>.env`, `chmod 600 root`, or a config file in `/etc/<app>/` when settings are richer than a list of variables (Vital Signs' `server.toml`). Never in the repo, never in the unit, never in a page. Secrets an admin enters in Settings follow section 11. |
| Data | `/var/lib/<app>/` |
| Caches | `/var/cache/<app>/` |
| Design updater state | `/var/lib/<app>/design/` |
| Logs | the journal: `journalctl -u <service>` |

**Keep tokens out of the access log.** gunicorn's default access line includes the query string and the referrer, and displays send read tokens as `?token=` (`API-STANDARD.md` 3). Add this to `ExecStart`, so the log has the path without the query string and no referrer:

```ini
--access-logformat '%%(h)s %%(t)s "%%(m)s %%(U)s %%(H)s" %%(s)s %%(b)s "%%(a)s"'
```

Every `%` is doubled because systemd reads `%` as one of its own specifiers. On a command line or in a Docker entrypoint, write it with single `%`s. Push-button links that carry a token in the path (Docket's `/n/<token>`) still show in this format. They're one-use and short-lived, and the journal is root-only.

New apps use one name for the folder, service and env file. Older apps keep the names they have (The Back Room is `hmm-browser`) rather than risk a rename.

**Apps that serve large files with Range requests** (video, audio): gunicorn's `wsgi.file_wrapper` can't seek, so Werkzeug's `send_file` reads and discards everything before the requested range. That made a seek halfway into a 300 MB video on NFS take 20 seconds in The Back Room. Hand `send_file` Werkzeug's own wrapper instead; copy `_seekable_files` from The Back Room's `backroom/web.py`, and time a mid-file Range request before switching an app to gunicorn.

**Background jobs** (rescans, imports, polling) start in `start_workers()`, which `wsgi.py` calls once in the gunicorn worker. Each job keeps its state in a dict with a `"running"` flag, and `health.py` lists those flags.

## 4. What every app has

- **Login:** a session cookie named after the app, `SameSite=Lax` and 90 days long, signed with a key kept in `/var/lib/<app>/`. The password is stored only as a hash and changed in Settings. Changing it logs out every other session. Every request is checked in one `before_request`, which lets through only `login`, `static` and `healthz`. Pages redirect to `/login?next=…`; `/api/*` answers `401 {"error": "Log in again."}`. An app where each person signs in as themselves follows section 9; endpoints that devices post to follow section 10; signing in with Pocket ID follows section 14.
- **`/healthz`:** no login, and it says nothing about the app's contents: `{"ok": true, "busy": ["import"]}`. `busy` names any job a restart now would cut short.
- **Settings page:** the app's own settings, then the password, then the **Design system** card (`DESIGN-SPEC.md` 7.14) last.
- **A version and an About page** (`DESIGN-SPEC.md` 7.15): `__version__` in the package, passed to `init_design(..., version=__version__)`, the shared sidebar footer (Sign out, theme switch, `v1.0.0 · sha · About`) and `/about`.
- **JSON APIs:** actions are `POST` with a JSON body, answering JSON. Errors are `{"error": "…"}` with a 4xx status, written for a person to read. These are the app's own page APIs. What other things read (displays, Docket, Home Assistant) is the public `/api/v1/` in **`API-STANDARD.md`**.
- **Feedback:** toasts (`toast.js`) for results, inline confirm popovers (`DESIGN-SPEC.md` 7.10) for anything destructive. Never `alert()` or `window.confirm()`.
- **Behind a proxy:** `ProxyFix(app.wsgi_app, x_for=0, x_proto=1, x_host=1)`, so links are right through h2s or Tailscale. Always write `x_for=0`: ProxyFix defaults to `x_for=1`, which makes `request.remote_addr` whatever `X-Forwarded-For` the client sends, so anyone could dodge the login lockout or pass the home-network check on `/setup` (section 9); nothing in front of our apps sets that header reliably.
- **The client's address, for every lockout** (the login lockout here and in section 9, ingest tokens in section 10, `du_api`'s bad-token lockout): behind the tunnel, trust `CF-Connecting-IP` only when `remote_addr` is the connector (`<APP>_TUNNEL_PEER`, default 192.168.4.122); otherwise use `remote_addr`. Every tunnel request comes from cloudflared, so keyed on `remote_addr` alone one stranger would lock out every tunnel visitor; but trusted from anywhere, a LAN client sends a new made-up header with each try and gets a fresh counter every time. Cloudflare overwrites the header, so from the connector it can't be faked. A test sends a different `CF-Connecting-IP` with each bad try from a LAN address and is still locked out, and one from the connector is keyed on the header; another sends a different `X-Forwarded-For` with each try, and `X-Forwarded-For: 192.168.4.122` with a `CF-Connecting-IP`, from a LAN address, and is still locked out (the `x_for=0` above). One setting for every lockout: pass the app's own to `du_api` too, `init_api(..., tunnel_peer=<the app's TUNNEL_PEER>)`, or `du_api` reads `DU_TUNNEL_PEER` and moving the connector means changing two. A check that only *refuses* a request carrying the header (the home-network check on `/setup`, section 9) stays as it is: faking the header only shuts the faker out. An ASGI server (uvicorn, an MCP endpoint) compares the real socket peer: `proxy_headers=True` with `forwarded_allow_ips` rewrites `scope["client"]` from `X-Forwarded-For` before the app sees it, so run uvicorn with `proxy_headers=False` and put `ProxyHeadersMiddleware` inside the lockout (FileBox's and Docket's MCP servers).
- **The code for all of this is `du_web.py`** (from DU 2.1), copied in by the updater: `client_addr`, `Lockout`, `csrf_token` and `csrf_ok`, `safe_next`, `from_outside` (the home-network check on `/setup`) and `security_headers`. Its docstring shows how to use it. A new app uses it from the start; an older one moves over when it's next worked on, **deleting its own versions in the same change**. The app keeps its passwords, users, sessions and pages. **Without Flask** (v2.6): `real_addr`, `outside`, `Lockout`, `too_many`, `same_token`, `safe_next` and `headers` take plain values, and the file imports with Flask not installed. Three exceptions stay in the app: Steve counts the peer as well as the header, Claude Watch refuses the tunnel altogether, and Vital Signs has a list of what the tunnel may reach.
- **Security headers:** every response has a `Content-Security-Policy`, `X-Content-Type-Options`, `Referrer-Policy` and, unless it's meant to be framed, `X-Frame-Options`. `du_web.security_headers(app, "<APP>", extra={...})` sends them and adds Pocket ID to `form-action` (section 14); `extra` is for maps, video and inline-script hashes. A page that sets its own keeps it.
- **A sign-in test:** the login page loads, a wrong password is refused, the right one gets in, a form without its token is refused, and the sixth wrong one is locked out. The updater's `/healthz` check can't see a broken login.
- **Caching:** pages are `no-store`, static files `no-cache`, and every static link carries `?v=` (section 12). On the Cloudflare tunnel, the app's hostname also needs the zone rules in section 13.

## 5. Git

- Each app is its own repo on GitHub under `marctew`. It's private unless other people are meant to install it.
- `/opt/<app>` is a checkout of it, and it stays clean: every change is committed, because the design updater refuses to run on uncommitted changes.
- Commit messages say what changed and why, in plain English. The design updater commits as "Design Uniformity".
- `.gitignore` has at least `__pycache__/`, `*.pyc`, `*.bak*` and `*.env`, plus `!deploy/*.env.example`.

## 6. Deploying: `scripts/update.sh`

Every app has one, run as root on its host. It:
1. with `--pull`, does `git pull --ff-only` first;
2. compiles the package, and stops without restarting if that fails;
3. asks `/healthz` whether anything is busy. If it is, it refuses, unless `--force` is given; with `--if-idle` it leaves the new code for the next restart and still succeeds;
4. restarts the service and waits up to a minute for `/healthz`. If that doesn't come, it prints the last of the journal and fails.

Exit codes: 0 means deployed (or deliberately left for later with `--if-idle`), 1 means something is wrong, 2 means a bad option.

Read `/healthz` with Python's `urllib`, not `curl`: not every LXC has `curl` (Vital Signs' doesn't).

## 7. The design updater

`/etc/design-uniformity/<app>.toml` for a standard app (`DESIGN-SPEC.md` 18.1 has every option):

```toml
app = "The Back Room"
repo = "/opt/hmm-browser"
state_dir = "/var/lib/hmm-browser/design"
channel = "stable"
deploy = "scripts/update.sh --if-idle"     # never cuts an import short
health = "http://127.0.0.1:8765/healthz"

[files]
"css/uniform.css" = "backroom/static/design/uniform.css"
"css/accents.css" = "backroom/static/design/accents.css"
"glyphs/icons.svg" = "backroom/static/design/icons.svg"
"js/design-card.js" = "backroom/static/design/design-card.js"
"js/toast.js" = "backroom/static/design/toast.js"
"tools/du_flask.py" = "backroom/du_flask.py"
"tools/du_web.py" = "backroom/du_web.py"
"DESIGN-SPEC.md" = "docs/design/DESIGN-SPEC.md"
"APP-STANDARD.md" = "docs/design/APP-STANDARD.md"
"PWA-ICONS.md" = "docs/design/PWA-ICONS.md"
```

In `web.py`: `from .du_flask import init_design` and `init_design(app, os.environ.get("<APP>_DESIGN_STATE", "/var/lib/<app>/design"))`.

## 8. Bringing an app up to the standard

One app at a time, each in its own commit:
1. Commit or discard anything uncommitted in `/opt/<app>`.
2. Restructure into the layout in section 2. **Move code, don't rewrite it.** Then prove nothing changed: load the old and new apps side by side against a copy of the data and compare their routes and the HTML of every page. The Back Room's split matched byte for byte.
3. Add `/healthz`, `wsgi.py`, `scripts/update.sh` and the gunicorn unit, and test them with gunicorn on a spare port against copied data.
4. Switch over while the app is idle. Keep the old unit file as a backup, and switch back if `/healthz` doesn't come up.
5. Point the design updater at the new paths, and press **Check now** on the card.
6. Add this line to the app's CLAUDE.md:

> Built to `docs/design/APP-STANDARD.md` and styled to `docs/design/DESIGN-SPEC.md`, with home screen icons to `docs/design/PWA-ICONS.md` (from `C:/ClaudeCowork/Design Uniformity`). Follow them; no one-off styles or layouts.

| App | Status |
|---|---|
| The Back Room | Reference app, 2026-11-04 |
| Vital Signs | Done 2026-11-04: gunicorn, `/healthz`, `scripts/update.sh`, restyled. Keeps its venv, TOML config and `server/` + `agent/` layout |
| PodBridge | Done 2026-11-04: Docker to systemd (the Docker leftovers were removed 2026-11-05), restyled, new icon 2026-11-05 |
| Encore | Done 2026-11-04: rewritten from aiohttp to a Flask package, restyled in Downloads blue |
| Binge Stats | Done 2026-11-04: `/healthz`, `scripts/update.sh` and the Settings card; stays in Docker and Tailwind (section 1) |
| claude-ops | Done 2026-11-04: restyled in place, design updates by hand only (section 1) |
| Muddy Paws | Built to the standard 2026-11-05 (v1.0.0), with the extensions in sections 9–11: a login per person, phone ingest with device tokens, and secrets entered in Settings. Uses a venv (section 1) for `aiotractive` and `cryptography` |
| SafeHarbour | Done 2026-12-02 (v1.0.0): Docker to systemd on LXC 464, restructured into the section 2 layout, restyled in graphite, `/api/v1` on `du_api.py`. Uses a venv (section 1) and pinned restic and rclone binaries; the unit's `ProtectSystem=strict` lets it write only its data folder and the restore share |
| DoorMan | Built to the standard 2026-12-07 (v1.0.0) on LXC 706: port forwarding with nftables as the Orbi's DMZ host, graphite, `/api/v1` on `du_api.py` with `dm_` tokens and webhooks. No venv: everything is from apt. Runs as its own user with only `CAP_NET_ADMIN`; a static nftables guard keeps everything but the LAN off the box |
| Junk Drawer | Built to the standard 2026-12-08 (v1.0.0) on LXC 465: a shared clipboard between the iPhone and Windows, Files and tools fuchsia. Single password with Pocket ID (section 14), device tokens (section 10) for the iOS Shortcut and the Windows agent, live updates by SSE. No venv: everything is from apt (Ubuntu 24.04 for `python3-authlib` 1.3). |
| Headroom | Done 2026-12-19 (v2.0.0): Docker to systemd on LXC 203, restructured into the section 2 layout, restyled in Media violet, single password with Pocket ID (section 14, `household-marc`), `/api/v1` on `du_api.py` with `hr_` tokens, LAN only (`HEADROOM_API_PUBLIC=0`). No venv: everything is from apt. A pinned BtbN ffmpeg (a month-end build, which BtbN keeps for two years) in `/opt/headroom-bin`. **The first app whose service isn't root:** it runs as `headroom` with `ProtectSystem=strict` and `ReadOnlyPaths=/mnt/unraid`, which is all that keeps it off the media share (mounted read-write in the LXC), so its updater config needs `state_owner = "headroom"` (`DESIGN-SPEC.md` 18.1) or the Design system card can't write its flags. The Docker set-up stays as the way back until 2026-12-26 |
| Pitwall | Built to the standard 2026-12-24 (v0.1.0) on LXC 472: iRacing race replays, laps, corners and debriefs, Media violet. Single password with Pocket ID (section 14, `household-marc`), device tokens (section 10) for the gaming PC's uploads, `/api/v1` on `du_api.py`, LAN only. No venv: everything is from apt. The package is `server/`, because the same repo holds the PC's half (`agent/`) and the engine both use. Runs as `pitwall` with `ProtectSystem=strict`, so its updater config needs `state_owner`. Each recording is worked out in a process of its own, one at a time, so its memory (up to 950 MB) is given back. |

Every app above except claude-ops is on the design updater (DoorMan's is installed; its first run waits on a deploy key that can push).

## 9. Apps with more than one person

Section 4 assumes one password for the app. When each person needs their own login (Muddy Paws: walks record who came), copy Paws' `paws/auth.py` and `paws/users.py`.

- **A `users` table:** `username` (unique, `COLLATE NOCASE`), `name` (what pages show), `pw_hash`, `role` (`admin` or `member`), `gen`, `created_at`, `pw_changed_at` and `removed_at`. There's no shared password and no password in `/etc/<app>.env`.
- **Roles:** admins add people, reset passwords, change roles and see the app's own settings and secrets; members change only their own name and password. Check with an `admin_required` decorator on each admin route, and refuse to demote or remove the last admin.
- **The session holds `uid` and `gen`.** `current_user()` loads the row once per request and only accepts it while `gen` matches. A password change, a reset by an admin or a removal does `gen = gen + 1`, which signs that person out everywhere; the person changing their own password is signed straight back in, so only their other sessions go. Everyone else stays signed in.
- **First run:** until the first admin exists, every page goes to `/setup`, and `/api/*` answers `503` saying so. `/setup` makes the first admin, and only works from the home network: a request carrying `CF-Connecting-IP` (or `CF-Ray`) came through the tunnel and gets `403`, as does any address that isn't private. Once anyone exists, `/setup` redirects to the login. Check again inside the insert's transaction, so two people can't both finish setup.
- **Removing someone** is soft: set `removed_at`, set `pw_hash` to `'!'`, bump `gen`, and rename the username to `<username>#removed-<id>` so it's free for someone new. Their rows elsewhere keep pointing at them, so history still shows their name. Their device tokens (section 10) stop working in the same transaction. Every query for current people says `removed_at IS NULL`.
- **Lockout, by address and by username:** 5 wrong passwords in 15 minutes from one address, or for one username, locks that key out for 15 minutes, counted in memory (one worker, section 1). A failed login waits a second before answering. `du_web.Lockout` does this (`attempt(addr, username)`), counting each check when it starts so guesses sent all at once can't get past it. The address is `CF-Connecting-IP` when the request came from the tunnel's connector, otherwise the remote address (section 4).
- **Passwords:** at least 10 characters when the app can be reached from the internet, with no leading or trailing space. Say why in the error.
- **CSRF:** every `POST`, `PUT`, `PATCH` and `DELETE` carries the session's token, as a `csrf_token` form field or an `X-CSRF-Token` header, checked in the same `before_request` as the login. An expired form flashes "That form had expired, so nothing was changed. Try again."
- **Per-person colours:** each person gets a `colour_slot`, the first chart palette slot nobody current has (`DESIGN-SPEC.md` 11), so they're the same colour on every chart and map.

## 10. Ingest endpoints with their own tokens

For things that post data in without a person at the keyboard: phone tracking apps (Paws' Overland, GPSLogger and OwnTracks), sensors, scripts. Copy `paws/ingest.py` and `paws/devices.py`.

- **Outside the login check.** The ingest routes (`/ingest/<source>`) are in the `before_request`'s open list, so each one checks its own token. Nothing else skips the login.
- **One token per device**, made in Settings: `<prefix>_` plus `secrets.token_urlsafe(24)`. Only its sha256 hash is stored, with the last 4 characters as a hint to tell devices apart. The token is shown once, on the page straight after adding the device or making a new token, with the setup steps for that device's app. A lost token is replaced, never shown again, and making a new one stops the old one at once.
- **In a header, never the URL:** `Authorization: Bearer <token>`, or Basic auth with the token as the password where the device's app only does that (OwnTracks).
- **A known token is never locked out.** At home every phone shares one public address, so one phone with a wrong token mustn't lock the others out. Look the token up first and let a match straight in. Only bad tokens count against the address: 5 in 15 minutes and that address gets `429` for 15 minutes. The tokens are 32 random characters, so the lockout only slows down someone guessing.
- **Errors say what to do:** `401 {"error": "That device token isn't known. Copy it again from Settings in Paws."}`. Answer success in the shape the device's app expects before it drops its batch (Overland needs `{"result": "ok"}`).
- **Safe to resend:** deduplicate on (device, timestamp), and cap a request's size (Paws takes 2,000 points).
- **Removing a device** is soft, as for people: set `removed_at` and overwrite `token_hash` so it can never match. What it sent stays.
- **Nothing reaches the log.** Use the access log format in section 3, which leaves out query strings. Paws logs the `CF-Connecting-IP` header in place of `%(h)s`, since every request through the tunnel comes from cloudflared.

## 11. Secrets an admin enters in Settings

Section 3 keeps secrets in `/etc/<app>.env`. An app may instead let an admin enter another service's login or API key in Settings, so it can be changed without a shell (Paws: the Tractive login and the Google server key). Copy `paws/secretbox.py`.

- **Encrypted at rest:** each value is encrypted with Fernet (the `cryptography` package) and kept in `<data>/secrets.json`, written atomically and `chmod 600`, owned by the service user.
- **The key is the only thing in `/etc/<app>.env`** (`<APP>_SECRET_KEY`; Paws' is `PAWS_SECRET_KEY`), so a copy of the data folder or a backup is useless without it. `python3 -m <app> make-key` prints a new one. Say in `deploy/<app>.env.example` that losing it means entering the secrets again, and changing it makes the saved ones unreadable.
- **Never sent back.** Pages only ask whether a secret is saved (`secretbox.has`), never for its value, and secrets are never logged. Once saved, the field is a password input with the placeholder "Saved – leave blank to keep" (`DESIGN-SPEC.md` 7.2), and blank keeps the saved one. A non-secret part of the same login, like the account's email, can be shown to an admin.
- **Admins only**, on the service's own Settings card, with **Save**, **Save and test**, and a **Remove** that asks first.
- **Save and test tests first, and saves only if it passes** (Paws' Tractive card: log in and list what it finds). On a failure nothing changes and the flash says why: "Not saved: …". On a pass it says what the test found.
- **Until the key is set:** saving says so and where to put it ("PAWS_SECRET_KEY isn't set in /etc/paws.env, so the login can't be saved."). Until a secret is entered, the pages that need it show a banner saying where to add it, and everything else works.
- **What isn't a secret** stays in the app's settings table. Paws' Google browser key has to reach the page to draw the map, so it isn't secret; its Google-side restrictions are what protect it, and it must differ from the server key.

## 12. Static files and caching

Two lessons from 9 Nov 2026, both invisible on the LAN because Cloudflare isn't in the path at home (section 13). HomeForm: a CSS fix didn't show on Marc's iPhone for hours after a deploy, because a cache between the app and the phone kept the old stylesheet. Encore: Cloudflare kept its signed-in JSON and served it to anyone. The first is an annoyance; the second is a hole in the password.

- **Every answer that isn't a static file is `no-store`, or `private` if a browser may keep it. Never leave one without a `Cache-Control`.** A shared cache (the tunnel's Cloudflare, section 13) treats an answer with no `Cache-Control` as one it may store, and then hands it to the next person who asks, signed in or not. Learned from Encore, 9 Nov 2026: its pages said `no-store`, but its JSON (`/api/queue`, `/api/status`, `/api/wanted`, `/api/library`) said nothing, and with the zone's `aggressive` cache level and section 13's Cache Rule, Cloudflare cached them from Marc's signed-in requests and served them to anyone, with no cookie. The password was bypassed for those paths, and the page's own polls got a stale copy. So:
  - pages, JSON, fragments, redirects and errors: `no-store`;
  - what a browser may keep (photos, posters, thumbnails, the API's images): `private, max-age=…`, never `public`. Flask's `send_file` says `public` when given a `max_age`, so the hook below swaps it;
  - static files (`/static/`): `no-cache`. They're the one thing that's the same for everyone.

  Do it once, in the app's `after_request`, for every response, not by `mimetype == "text/html"`; a check on HTML alone is what missed Encore's JSON. Encore's `harden()` in `encore/web.py` is the reference:

  ```python
  if request.endpoint == "static":
      resp.headers["Cache-Control"] = "no-cache"   # revalidate, so a deploy's CSS and JS show at once
      return resp
  # Everything else is someone's own: never in a shared cache. What sets its own caching keeps its
  # max-age but is made private (du_api's feeds and images, photos, an SSE stream's no-cache).
  words = [w.strip() for w in resp.headers.get("Cache-Control", "").split(",")
           if w.strip() and w.strip().lower() != "public"]
  if not words:
      words = ["no-store"]
  elif not {"private", "no-store"} & {w.lower() for w in words}:
      words.insert(0, "private")
  resp.headers["Cache-Control"] = ", ".join(words)
  ```

  `no-cache` doesn't mean "don't keep it": the browser keeps the file and asks each time whether it changed, and Flask answers `304` from the file's ETag, so it costs a round trip, not a download. Responses that set their own caching (images and feeds in `API-STANDARD.md` 6 and 10, display pages in 9) keep their `max-age`, made `private`. An app that isn't Flask does the same in its own middleware (claude-ops: every answer `no-store`).
- **Test it** in `tests/test_caching.py` (or the app's own checks): a signed-in JSON answer and a redirect to the login are `no-store`, a photo or image is `private`, a static file is `no-cache`, and nothing says `public`. Check from outside too (section 13): with no cookie, `curl -sI https://<app>.marctew.co.uk/<a JSON path>` must never say `cf-cache-status: HIT`.
- **Every static link is versioned with `?v=<file's mtime>`**, so a changed file is a new address and no cache can serve the old copy. `du_flask` does this for every `url_for('static', filename=...)` from `init_design` (v1.19), so an app gets it on its next design update. A link that already passes `v=` (the `v=app_version` icons in `PWA-ICONS.md`) keeps its own; `init_design(..., version_static=False)` turns it off. An app that isn't on `du_flask` copies `static_version` from HomeForm's `homeform/web.py`, and its test `tests/test_pages.py::test_static_links_carry_a_version` (the page's `href` and `src` end in `?v=<digits>`).
- **Only links made with `url_for` are versioned.** Write static links with `url_for('static', ...)`, never as a hard-coded `/static/...` path.
- **JS modules imported relatively aren't versioned.** `import "./x.js"` inside a module, and `url()`s and `@import`s inside a stylesheet, are fetched by the browser at their plain address. With `no-cache` honoured they revalidate anyway, which is why section 13's Cache Rule matters as well as the `?v=`: without it, Cloudflare tells the browser to keep those for 4 hours.

## 13. On the Cloudflare tunnel

When an app's hostname is added to the tunnel (`<app>.marctew.co.uk`), the `marctew.co.uk` zone needs its rules to cover it. These are zone-wide settings that are right for other sites and wrong for ours, so the apps get exceptions; the zone defaults stay as they are.

**The zone is at its 10 Cache Rules (the plan's limit), so don't add a rule for a new app: add its hostname to the two shared rules below.** Each rule's expression has an `http.host in { ... }` set; put the new hostname in both sets. In the zone, Caching → Cache Rules, or by API in the zone ruleset phase `http_request_cache_settings` (edit the existing rules; don't create new ones). Until 8 Dec 2026 each app had its own browser-cache rule, which is how the zone filled up; the older per-app rules can be folded into the shared one when a slot is needed.

- [ ] **Add the hostname to the shared Cache Rule that lets browsers keep the app's own `Cache-Control`. Every app on the tunnel.** The zone's Browser Cache TTL is 4 hours (`browser_cache_ttl` = 14400), and Cloudflare replaces a response's `no-cache` with `max-age=14400` on the way out, so phones away from home keep old CSS and JS for up to 4 hours after a deploy (section 12). The rule:

  ```json
  {
    "description": "Apps: browsers keep each app's own Cache-Control (one shared rule; add new apps' hostnames to its set)",
    "expression": "(http.host in {\"backroom.marctew.co.uk\" \"<app>.marctew.co.uk\" ...})",
    "action": "set_cache_settings",
    "action_parameters": { "browser_ttl": { "mode": "respect_origin" } }
  }
  ```

  Check from outside with `curl -sI https://<app>.marctew.co.uk/static/<app>.css | grep -i cache-control`: it should say `no-cache`, not `max-age=14400`.
- [ ] **Add the hostname to the shared Cache Rule that keeps Cloudflare's edge cache off everything but `/static/`. Every app on the tunnel.** A second layer behind section 12's headers, from 9 Nov 2026 (Encore): if an app ever answers without a `Cache-Control` again, Cloudflare still won't keep it. The rule:

  ```json
  {
    "description": "Apps: never keep anything but /static/ in Cloudflare's cache",
    "expression": "(http.host in {\"encore.marctew.co.uk\" \"<app>.marctew.co.uk\" ...} and not starts_with(http.request.uri.path, \"/static/\"))",
    "action": "set_cache_settings",
    "action_parameters": { "cache": false }
  }
  ```

  It only stops Cloudflare storing answers; browsers still follow the app's own `Cache-Control`, through the rule above. Check from outside, with no cookie, that a signed-in path such as `/api/status` answers `cf-cache-status: BYPASS` or `DYNAMIC`, never `HIT`.
- [ ] **A Configuration Rule turning Browser Integrity Check off for the API. Only if the app has `/api/v1/` or display pages.** Phase `http_config_settings`, `bic: false` for `http.host eq "<app>.marctew.co.uk" and (starts_with(http.request.uri.path, "/api/v1/") or starts_with(http.request.uri.path, "/display/"))`. `API-STANDARD.md` 4 has why.
- [ ] **The same for device-token routes (section 10). Only if the app has them.** The iOS Shortcut and a desktop agent aren't browsers either, so Browser Integrity Check answers them with error 1010. Junk Drawer's, for example: `bic: false` for `http.host eq "junkdrawer.marctew.co.uk" and starts_with(http.request.uri.path, "/api/device/")`. Check from outside that a POST with a bad token gets the app's own 401 JSON, not Cloudflare's 1010.
- [ ] **Check it through the tunnel, not just on the LAN.** Cloudflare isn't in the path at home, so neither problem shows there. Load the app on a phone off Wi-Fi after a deploy.


## 14. Sign in with Pocket ID

One sign-in for every app, with a passkey, through **Pocket ID** (a self-hosted OpenID Connect provider) at `https://auth.marctew.co.uk`. Built and piloted on HomeForm, 8 Dec 2026. `POCKET-ID-LXC.md` is how Pocket ID itself was built (LXC 707) and how to rebuild it.

- **Pocket ID says who someone is; the app still decides what they can do.** The app keeps its users table (or its one password), roles, `gen`, its 90-day session, CSRF and `admin_required` (sections 4 and 9). Pocket ID only replaces checking a password.
- **Optional per person.** A person links their account from Settings and then signs in with **Sign in with Pocket ID**. Anyone not linked signs in with their password exactly as before. Nobody has to be in Pocket ID for an app to keep working.
- **Optional per app.** Without its four settings an app's login page is as it was. Apps take it one at a time (`COMPLIANCE.md`). Control Room never depends on it, and nor does claude-ops: they're how the lab is fixed when something's wrong. claude-ops **may offer it but never needs it** (decided 8 Dec 2026): Sign in with Pocket ID is an extra on its admin page, its password always stays and always works, and there's no "Only sign in with Pocket ID" switch. Its admin page is Starlette (section 1), so it has its own port of `du_auth.py` (claude-ops' `app/sso.py` and `SPEC-sso.md`), kept by hand: a security fix to `du_auth.py` is ported there too.
- **Browsers only.** `/api/v1/` tokens (`API-STANDARD.md` 3), device tokens (section 10), `/display/` and `/healthz` don't change.
- **Not single sign-out.** Each app has its own cookie, and on iOS each home screen app has its own cookie jar, so signing out of one app leaves the others signed in, and a home screen app asks for the passkey once, then its own session covers it.
- **Decided against:** a cookie shared across `.marctew.co.uk` (doesn't work on LAN addresses, and every app would share one secret); Cloudflare Access as the identity (tunnel only, and nothing works with the internet down); forward-auth behind a reverse proxy (there's no shared proxy, and section 9 apps need a real person, not a header).

### In Pocket ID: one client per app, and a group

- **Groups say who may use which apps.** `household` is for the apps Marc and Sarah both use (HomeForm, Muddy Paws and most apps built here). `homelab` is for admin tools that only Marc reaches (Proxmox, Immich). Decided 8 Dec 2026 instead of a group per app, so that adding Sarah to Pocket ID means one group, and never lets her past Pocket ID for the admin tools.
- **Ask Marc which group, every time.** When Claude builds an app or adds Pocket ID to one, it asks Marc which group the app gets (most often `household`), before it runs anything. It doesn't assume, even when the answer looks obvious. `pocketid_app.py` won't run without `--group` for the same reason.
- **Set it up with `tools/pocketid_app.py`**, run on 707 as root (it's at `/usr/local/sbin/pocketid-app` there; `POCKET-ID-LXC.md` 10 has its API key):

  ```
  pocketid-app app <app> --name "<App>" --group household --public https://<app>.marctew.co.uk \
      --lan http://<LAN address>:<port> --member marctew --prefix <APP>
  ```

  It shows what it would do; add `--apply` to do it. It makes the confidential client with the client ID `<app>`, both `/auth/callback` URLs, both `/login` logout URLs, PKCE, the app's address as its launch URL, and only the group allowed; the group too if it's new, with the people given. The secret is written to `/root/pocket-id-secrets/<app>` on 707, readable by root only, and never printed. It prints the env lines. Run it again at any time: it adds what's missing and never takes anything away (a member, a group, a URL or a secret). `--logo-url` sets the client's logo; `new-secret <app>` makes another secret.
- **The secret goes to the app sealed**, so nobody sees it, Claude included, and Marc doesn't have to carry it (decided 8 Dec 2026, first done for Muddy Paws):
  1. On the app's LXC, `tools/pocketid_inbox.py start` (as root) makes a one-off key pair in `/root/.pocketid-inbox` and prints its public half.
  2. On 707, `pocketid-app seal <app> --to <that public key, saved in a file>` encrypts the secret to it (RSA-OAEP), prints the result as base64, and deletes its own copy.
  3. That goes into `/root/.pocketid-inbox/sealed.b64` on the app's LXC, and `pocketid_inbox.py install --env /etc/<app>.env --prefix <APP> --client-id <app> --redirects "<both callback URLs>" --sealed /root/.pocketid-inbox/sealed.b64` opens it and adds the four lines, keeping the file's owner and mode and a dated backup. It stops if the lines are there already (`--replace` for a new secret), and removes the inbox whatever happens.
  4. Restart the app (its `update.sh`, which won't restart it mid-task).

  The two scripts are copied to the two LXCs by hand (`ssh_write_file`), not by the updater. **No copy of a client secret is kept in Vaultwarden:** if one is ever lost, `new-secret` makes another, sealed across the same way with `--replace`.
- **`pocketid-app list`** shows every client (type, PKCE, URLs, allowed groups, secrets) and every group with its people, and flags a client anyone may use and a group nobody is in. It's the first thing to look at when someone sees "You are not allowed to access this service" from Pocket ID: they aren't in any of the app's groups (it caught Marc in the pilot). Taking someone out of a group stops them signing in with Pocket ID to all of its apps at once.
- **By hand** (Admin → OIDC Clients → Add), if the script can't be used: the name, **Confidential Client** and both callback URLs; copy the secret when it's shown. Then on the client's own page (the create form doesn't have them) the logout URLs, PKCE, and the allowed group. A client made by hand gets a random ID; the script finds it by its name later.

### In the app

- **`tools/du_auth.py`** is copied in by the updater as `<app>/du_auth.py`, with `templates/partials/sso_button.html` and `sso_card.html`. Three lines in the app's `[files]` (section 7). It needs Authlib 1.3 or later and requests: `python3-authlib` and `python3-requests` from apt, or `authlib>=1.3,<2` and `requests` in the venv's `requirements.txt`.
- **Four settings in `/etc/<app>.env`**, listed commented out in `deploy/<app>.env.example`. Without all four, nothing changes. The file is read when the app starts, so **restart after editing it**.

  ```
  <APP>_OIDC_ISSUER=https://auth.marctew.co.uk
  <APP>_OIDC_CLIENT_ID=...
  <APP>_OIDC_CLIENT_SECRET=...
  <APP>_OIDC_REDIRECTS=https://<app>.marctew.co.uk/auth/callback http://<LAN address>:<port>/auth/callback
  ```

  `REDIRECTS` must match the client's callback URLs exactly. The app builds its callback from the request (ProxyFix's `x_proto` and `x_host`), so the LAN address comes back to the LAN address, and uses it only if it's in the list.
- **`init_sso(app, prefix="<APP>", app_name="<App>", find=..., link=..., sign_in=..., current=...)`**, as in HomeForm's `auth.init_sso`. `find(sub)` returns the current person with that subject, `link(person, sub)` stores it (or returns why not), `sign_in(person)` is the app's own sign-in, and `current()` the signed-in person. Pass the app's own `csrf_ok` and `safe_next` where it has them. The app's `safe_next` must refuse (return its home path for) anything with a control character (ord < 32 or 127) or a backslash, anything `urlsplit` gives a scheme or netloc, and anything not starting with a single `/`: browsers strip tabs and newlines, so a plain `startswith` check lets `/<tab>/evil.example` through as `//evil.example`, and a raw newline is a 500. Its `csrf_ok` compares `.encode()`d bytes (`hmac.compare_digest` on str raises on non-ASCII). `du_auth`'s own defaults do both (v1.31).
- **`du_auth.OPEN_ENDPOINTS` go in the `before_request`'s open list.** `/auth/sso` checks its own CSRF token and the callback its own `state`. `/auth/sso/link` goes through the login and CSRF check like any other route.
- **The CSP's `form-action` must allow Pocket ID.** Browsers check where a form's redirect lands against `form-action`, so with `form-action 'self'` alone the sign-in button and Sign out silently do nothing. Add `du_auth.form_action_source("<APP>", app.config)`: Pocket ID's origin while SSO is set up, else nothing.
- **Sign out** calls `du_auth.end_session_url(<login page, absolute>)` before clearing the session and goes there if it isn't `None`. After a Pocket ID sign-in that's Pocket ID's end-session page, which asks "sign out?" and comes back to the login page, so the next sign-in asks for a passkey again.
- **The login page** includes `partials/sso_button.html` inside its card, above (not inside) the password form. While SSO is on, make the password form's button `btn-ghost` so Pocket ID is the one primary button.
- **Settings** includes `partials/sso_card.html` under the password card, with `sso_linked`, `sso_password_off` and `sso_urls` (`unlink`, `password_off`) set. Messages for the person (a refused sign-in, "Linked") are kept in the session and shown by whichever of the two partials is on the next page, so the app needs no new message handling.

### People and passwords (section 9 apps)

A numbered migration, copied from HomeForm's `010_sso.sql`:

```sql
ALTER TABLE users ADD COLUMN oidc_sub TEXT;
ALTER TABLE users ADD COLUMN password_off INTEGER NOT NULL DEFAULT 0;
CREATE UNIQUE INDEX users_oidc_sub ON users (oidc_sub) WHERE oidc_sub IS NOT NULL;
```

- **Only Pocket ID's `sub` identifies someone**, never the name or email it sends. A `sub` nobody has gets no session: "That Pocket ID account isn't linked to anyone in <App> yet. Sign in with your password, then link it in Settings." No account is ever made from Pocket ID.
- **Linking is done by the person, signed in, from Settings.** An admin can't link someone else: it would need their passkey. The callback checks that the person who started linking is still the one signed in, and refuses a `sub` someone else has.
- **Only sign in with Pocket ID** (`password_off`) can only be turned on from a session that came through Pocket ID (`du_auth.came_via_sso()`), so the person has just shown it works. A right password for such an account gets "<Name> signs in with Pocket ID. Use the button above.", said only after the password is checked, so it doesn't tell a stranger who uses Pocket ID.
- **At least one admin always keeps a working password**, so the app can be reached with Pocket ID or the internet down. Turning `password_off` on, demoting an admin and removing an admin are all refused if they'd leave no admin with one: "Keep a password on at least one admin, so you can get in if Pocket ID is down." Those passwords live in Vaultwarden.
- **An admin's password reset turns `password_off` off**, so a reset password always works. **Unlink** turns it off too.
- **Removing someone** (section 9) also sets `oidc_sub = NULL` in the same transaction.
- **The lockout (section 9) is for passwords only.** A refused Pocket ID answer doesn't count against an address or a username.
- **Taking access away now:** remove the person or reset their password in each app (bumping `gen`). Taking them out of the app's Pocket ID group stops new sign-ins but not sessions already open (up to 90 days): the apps don't ask Pocket ID again during a session, on purpose, so Pocket ID isn't in the path of every request.

### Single-password apps (section 4)

No users table: the linked subjects are a list, anyone listed is signed in as the app's one user, and the password always stays. Built first on Docket (`docket/auth.py`, 2728b70); every other single-password app copies its shape.

- **Where:** `sso_subs`, a JSON list of strings, in the same store as the password hash (Docket's `auth.json`, a settings table elsewhere). Empty or missing means none. Whatever resets the password store, the documented recovery route, forgets the links too. Changing the password rewrites the store, so carry `sso_subs` across.
- **The person:** a constant `OWNER = {"id": "owner", "name": "<App>"}`. `current()` is `OWNER` while the session is signed in at the current generation, else `None`.
- **`find(sub)`** is `OWNER` only if a password is set **and** `sub` is in `sso_subs`. With no password the app is open or waiting for setup, and Pocket ID never signs anyone in to it. The button and card show nothing until a password exists.
- **`link(person, sub)`** adds `sub` if it isn't there (linking twice is fine) and returns `None`. Several may be linked (Marc's, and Sarah's if she uses the app): each signs in as the app's one user.
- **`sign_in(person)`** is exactly what a right password does (a new session, permanent, signed in at the current generation, a CSRF token): factor the password route's success into it and call it from both.
- **Settings card:** `sso_linked = bool(sso_subs)`, `sso_password_off = None` (no "Only sign in with Pocket ID" switch: the password always stays), `sso_urls = {"unlink": ...}`. **Unlink** (POST, signed in, CSRF) empties the list: it removes every linked account, which is how access through Pocket ID is taken away.
- **A password change** bumps the generation as before, signing out every session including Pocket ID ones, and keeps `sso_subs`.
- **The lockout is for passwords only**, as for section 9 apps.
- **Tests:** Docket's `tests/test_sso.py`: off without the settings; the button, `btn-ghost` and `form-action`; link, sign out, sign in with Pocket ID, over LAN http and through the tunnel (the callback each builds must be in `REDIRECTS`); two subjects, then Unlink; an unlinked `sub`; refused and cancelled answers not counting towards the lockout; `set_password` keeping the list and signing Pocket ID sessions out; no password means no sign-in; sign-out to Pocket ID's end-session page; and the token-authorised paths (`/api/v1/`, `/display/`, push buttons, capture) unchanged.

### Phones

- Safari tabs (iPhone and Mac) go straight through Pocket ID once it has a session. A home screen app shows Pocket ID inside the app with a small bar at the top and comes back to it, on Wi-Fi and away (checked on HomeForm, 8 Dec).
- **A passkey on each device is the simple way.** Bitwarden's passkey worked on Marc's PC but didn't show on his iPhone, so he added a second passkey for the phone (iCloud Keychain) from Pocket ID's account page, by QR code from the PC. That's also the spare.
- If a passkey is lost: an admin's one-time sign-in code from Pocket ID's admin page, or on LXC 707 `pocket-id one-time-access-token <username>` (`POCKET-ID-LXC.md` 9), then a new passkey.

### Tests

`tools/check_du_auth.py` runs `du_auth.py` against a fake Pocket ID on 127.0.0.1 (discovery, keys, and a token endpoint that checks the client secret and PKCE): a good sign-in; a bad signature, the wrong `aud`, `iss` or `nonce`, an expired token, no `sub`, a code for another PKCE challenge; a wrong or stale `state`; a cancel; no CSRF token; an unsafe `next`; an unregistered address; Pocket ID down or hanging (every call gives up after 10 seconds); SSO off; linking, someone else's `sub`, a different person by the end; a new signing key; sign-out; and the CSP helper. It passes on Authlib 1.3.0 and 1.9. An app's own tests stub Pocket ID and cover its side, as HomeForm's `tests/test_sso.py`: the button and CSP, link, sign in, an unlinked `sub`, a refused answer, the password switch and every rule above, removal, and sign-out. `tools/check_pocketid_app.py` runs `pocketid_app.py` against a fake of Pocket ID v2.19's admin API (whole-client updates, paged lists, caller-chosen IDs and secrets).

### Adding an app: checklist

- [ ] Ask Marc which Pocket ID group the app gets (usually `household`).
- [ ] `pocketid-app app ... --group <it>` on 707, then with `--apply`; the secret sealed across into `/etc/<app>.env` (`pocketid_inbox.py start`, `seal`, `install`).
- [ ] The design release with `du_auth.py`, and its three `[files]` lines.
- [ ] Authlib and requests (apt or `requirements.txt`).
- [ ] The migration (section 9 apps), `init_sso`, the open endpoints, `form-action`, Sign out, the login button, the Settings card, and the rules above, with tests.
- [ ] Restart the app.
- [ ] Check: link, sign out (Pocket ID's "sign out?" and back), sign in with Pocket ID, on the PC and in the iPhone's home screen app off Wi-Fi.
- [ ] A row in `COMPLIANCE.md`.

## 15. Pushes to a phone

Through the self-hosted ntfy, with **`du_notify.py`** (from DU 2.4), copied in by the updater. Its docstring shows how to use it. A new app uses it from the start; an older one moves over when it's next worked on, **deleting its own sender in the same change**.

- **The module sends** and says what happened: `sent.error` is a sentence for Settings, and `sent.temporary` says whether trying again could help. It never raises for a push that didn't go, never follows a redirect, and never puts the token in an error or the log.
- **The app keeps** what to send, when, how often, the wording, and any history. Each kind of push has its own switch in Settings, and one that would repeat is sent once until it's put right.
- **Each app has its own topic and its own write-only token**, kept as in section 11.
- **`press()` buttons need a single-use token in their address:** anyone holding the push can use it, with no login.
- **Links use the app's public address** if it has one, or the push only opens at home.
- **Settings has a Test button** that sends a real push and shows `sent.error`.

## 16. Showing in Home Assistant

Over MQTT discovery, with **`du_mqtt.py`** (from DU 2.4) and `paho-mqtt` (1.6 from Ubuntu, or 2.x). The app says what Home Assistant should see and what a command does. The module keeps the connection, sends what has changed, clears entities that go, and marks the app unavailable when it stops.

- **Never change a live entity's `unique_id` or topics:** its history, dashboards and automations come loose. When an older app moves to the module, a test holds its discovery to exactly what it was.
- **`default_entity_id`, not `object_id`**, which Home Assistant no longer reads. It only matters when an entity is first added.
- **Commands kept by the broker are ignored**, or they'd run again at every reconnect. An automation that publishes to an app must not set `retain`.
- **What a command may do** is the app's to decide, and anything that loosens a safety limit stays on the app's own page. claude-ops can be switched off from Home Assistant, not on.
- **Pass `known`** if entities come and go (a job, a screen, a person), so one deleted while the app was stopped still leaves Home Assistant.
- **Settings shows `bridge.status`** and has a Test button (`try_broker`). The broker's password is kept as in section 11.
- **Exception:** Open House is written with asyncio, so it keeps its own client.
