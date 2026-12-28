"""Typed access to the settings table. Nothing else reads it directly."""
from __future__ import annotations

import copy
import json
import sqlite3
from typing import Any

DEFAULTS: dict[str, Any] = {
    "plex.url": "",
    "plex.token": "",
    "plex.verify_tls": True,
    "plex.client_id": "",
    "plex.pending_token": "",      # token from PIN sign-in, before a server is chosen
    "poll.interval_s": 5,
    "poll.use_websocket": True,
    "ingest.min_play_s": 30,
    "ingest.grace_polls": 3,
    "ingest.watched_pct.movie": 85,
    "ingest.watched_pct.episode": 85,
    "ingest.watched_pct.track": 50,
    "ingest.group_resume_h": 24,
    "binge.gap_min": 30,
    "binge.min_episodes": 3,
    "abandoned.days": 60,
    "library.sync_h": 6,
    "library.stale_months": 12,
    "library.barely_share": 0.15,    # Barely watched: under this share of a show's size watched in the window
    "library.barely_min_gb": 100,    # ... and at least this big
    "library.last_sync_at": 0,
    "library.recent_check_min": 10,
    "plex.watched_sync": True,       # read each user's watched flags from Plex (docs/specs/plex-watched.md)
    "plex.watched_sync_h": 6,
    "plex.watched_last_sync_at": 0,
    "library.last_recent_check_at": 0,
    "notify.digest_wait_min": 10,
    "users.last_sync_at": 0,
    "geo.enabled": True,
    "geo.last_run_at": 0,
    "wrapped.server_salt": "",     # rotated to revoke the server-wide Wrapped links
    "wrapped.last_run_at": 0,
    "map.tile_url": "",            # blank = OpenStreetMap's standard tiles (no key needed)
    "map.tile_attribution": "",
    "ui.timezone": "Europe/London",
    "ui.theme": "dark",
    "auth.sso_subs": [],          # Pocket ID subjects linked to the admin (services/sso.py); [] = none
    "ui.public_url": "",           # e.g. https://binge.example.com; share links use it when set
    "mqtt.enabled": False,
    "mqtt.host": "",
    "mqtt.port": 1883,
    "mqtt.username": "",
    "mqtt.password": "",
    "mqtt.tls": False,
    "mqtt.base_topic": "bingestats",
    "mqtt.discovery_prefix": "homeassistant",
    "mqtt.tracked_users": [],      # user ids that get a "watching" sensor and a stop button
    "sonarr.url": "", "sonarr.api_key": "", "sonarr.link_url": "",   # link_url: address for "Open in" buttons
    "radarr.url": "", "radarr.api_key": "", "radarr.link_url": "",
    "sabnzbd.url": "", "sabnzbd.api_key": "",
    "sabnzbd.categories": "",      # which to show on Downloads: "" = Sonarr's and Radarr's, "*" = all, or "tv, movies"
    "sabnzbd.allow_moves": False,  # drag jobs in SABnzbd's queue from Downloads (the one write to SABnzbd)
    "sabnzbd.moved_at": 0.0,       # set by the web process after a move; the download watcher rereads the queue
    "boxoffice.url": "",             # Box Office: Requested by (read) and deleting from Find space (write token)
    "boxoffice.token": "",
    "boxoffice.link_url": "",        # address for "Ask in Box Office" links; blank uses the URL above
    "boxoffice.user_map": {},        # Box Office name -> Binge user id (or null: nobody)
    "boxoffice.last_sync_at": 0,
    "boxoffice.status": {},          # written by the worker: {"ok", "error", "at", "requests"}
    "headroom.url": "",              # HeadRoom: which files it has converted (read token)
    "headroom.token": "",
    "headroom.link_url": "",
    "headroom.last_sync_at": 0,
    "headroom.status": {},           # written by the worker: {"ok", "error", "at", "conversions", "version"}
    "arr.sync_h": 3,
    "arr.last_sync_at": 0,
    "tmdb.api_key": "",              # TMDB API key or read access token, for the season outlook
    "tmdb.last_run_at": 0,
    "pins.last_week_at": 0,          # when the Monday "week ahead" messages last went out
    "pins.show_specials": False,     # season 0 on the calendar
    "pins.show_unmonitored": False,  # episodes Sonarr isn't fetching
    "backup.keep": 7,
    "backup.last_run_at": 0,
    "auth.proxy_header": "",
    # Written by the worker, read by the UI.
    "worker.heartbeat_at": 0,
    "worker.last_error": "",
    "mqtt.status": "Switched off",
    "mqtt.published": [],          # discovery topics Home Assistant has, so one that goes can be removed
    "mqtt.published_users": [],    # everyone tracked so far, so untracking can clear what they were watching
}

# Keys never shown back in the UI or logged.
STRING_LISTS = {"auth.sso_subs", "mqtt.published"}   # lists of strings; every other list is of ids
SECRET_KEYS = {"plex.token", "plex.pending_token", "mqtt.password", "wrapped.server_salt",
               "sonarr.api_key", "radarr.api_key", "sabnzbd.api_key", "tmdb.api_key",
               "boxoffice.token", "headroom.token"}

# Bounds for numeric settings edited in the UI.
BOUNDS: dict[str, tuple[int, int]] = {
    "poll.interval_s": (2, 30),
    "ingest.min_play_s": (0, 600),
    "ingest.grace_polls": (1, 20),
    "ingest.watched_pct.movie": (1, 100),
    "ingest.watched_pct.episode": (1, 100),
    "ingest.watched_pct.track": (1, 100),
    "ingest.group_resume_h": (0, 168),
    "library.sync_h": (1, 168),
    "plex.watched_sync_h": (1, 168),
    "library.recent_check_min": (2, 120),
    "notify.digest_wait_min": (0, 240),
    "mqtt.port": (1, 65535),
    "binge.gap_min": (5, 240),
    "binge.min_episodes": (2, 20),
    "abandoned.days": (7, 730),
    "library.stale_months": (1, 60),
    "library.barely_min_gb": (0, 100000),
    "backup.keep": (1, 60),
    "arr.sync_h": (1, 48),
}


def get(conn: sqlite3.Connection, key: str) -> Any:
    if key not in DEFAULTS:
        raise KeyError(key)
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return copy.deepcopy(DEFAULTS[key])
    return json.loads(row[0])


def get_many(conn: sqlite3.Connection, prefix: str = "") -> dict[str, Any]:
    out = {k: copy.deepcopy(v) for k, v in DEFAULTS.items() if k.startswith(prefix)}
    for row in conn.execute("SELECT key, value FROM settings WHERE key LIKE ?", (prefix + "%",)):
        if row[0] in DEFAULTS:
            out[row[0]] = json.loads(row[1])
    return out


def set(conn: sqlite3.Connection, key: str, value: Any) -> None:  # noqa: A001 - mirrors get()
    if key not in DEFAULTS:
        raise KeyError(key)
    default = DEFAULTS[key]
    if isinstance(default, bool):
        value = bool(value)
    elif isinstance(default, int):
        value = int(value)
        if key in BOUNDS:
            lo, hi = BOUNDS[key]
            if not lo <= value <= hi:
                raise ValueError(f"{key} must be between {lo} and {hi}")
    elif isinstance(default, float):
        value = float(value)
        if key == "library.barely_share" and not 0 < value < 1:
            raise ValueError(f"{key} must be between 0 and 1")
    elif isinstance(default, str):
        value = str(value)
    elif key in STRING_LISTS:
        value = list(dict.fromkeys(str(v) for v in value if v))   # kept in order, once each
    elif isinstance(default, list):   # lists are of ids
        value = sorted({int(v) for v in value})
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value)),
    )


def plex_configured(conn: sqlite3.Connection) -> bool:
    return bool(get(conn, "plex.url") and get(conn, "plex.token"))
