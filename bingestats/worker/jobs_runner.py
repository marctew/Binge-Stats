"""Runs queued jobs on their own thread and connection, so a long import or
library sync never delays session polling."""
from __future__ import annotations

import logging
import threading
import time

from .. import db
from ..arr.client import ArrError
from ..importers import tautulli
from ..plex.client import PlexError
from ..services import activity, backups, binges, geo, jobs, settings, wrapped
from .library_sync import sync_libraries, sync_users

log = logging.getLogger(__name__)


class JobRunner(threading.Thread):
    def __init__(self, cfg, stop: threading.Event, wake: threading.Event):
        super().__init__(name="jobs", daemon=True)
        self.cfg = cfg
        self.stop_event = stop
        self.wake = wake
        self.current: int | None = None

    def run(self) -> None:
        conn = db.connect(self.cfg.db_path)
        n = jobs.fail_orphans(conn)
        if n:
            log.warning("marked %d interrupted job(s) as failed", n)
            from .boxoffice import unsent_after_restart
            unsent_after_restart(conn)
        while not self.stop_event.is_set():
            job = jobs.claim_next(conn)
            if job is None:
                self.wake.wait(2)
                self.wake.clear()
                continue
            self.current = job["id"]
            log.info("job %d %s started", job["id"], job["kind"])
            t0 = time.monotonic()
            try:
                result = run_job(conn, self.cfg, job)
            except (tautulli.TautulliImportError, PlexError, LookupError, ArrError) as e:
                jobs.fail(conn, job["id"], str(e))
                log.warning("job %d %s failed: %s", job["id"], job["kind"], e)
            except Exception as e:  # noqa: BLE001
                log.exception("job %d crashed", job["id"])
                jobs.fail(conn, job["id"], f"{e.__class__.__name__}: {e}")
            else:
                jobs.finish(conn, job["id"], result)
                log.info("job %d %s done in %.1fs: %s", job["id"], job["kind"], time.monotonic() - t0,
                         {k: v for k, v in result.items() if not isinstance(v, (list, dict))})
            self.current = None
        conn.close()


def run_job(conn, cfg, job: dict) -> dict:
    jid, kind, params = job["id"], job["kind"], job["params"]

    def progress(pct: int, message: str) -> None:
        jobs.progress(conn, jid, pct, message)

    if kind == "tautulli_check":
        return tautulli.inspect(conn, params["path"], cfg.data_dir / "tmp")
    if kind == "tautulli_import":
        result = tautulli.run(conn, params["path"], cfg.data_dir / "tmp", progress)
        if settings.get(conn, "geo.enabled"):
            jobs.ensure(conn, "geo")
        jobs.ensure(conn, "rebuild_binges")
        wrapped.clear(conn)
        return result
    if kind == "geo":
        return run_geo(conn, cfg, progress)
    if kind == "rebuild_binges":
        with db.transaction(conn):
            result = binges.rebuild(conn, progress)
            wrapped.clear(conn)   # longest binges may have changed
        return result
    if kind == "arr_sync":
        from . import arr_sync
        result = arr_sync.run(conn, progress)
        settings.set(conn, "arr.last_sync_at", int(time.time()))
        return result
    if kind == "tmdb_sync":
        from . import tmdb_sync
        return tmdb_sync.run(conn, progress)
    if kind == "pin_guides":
        from . import arr_sync
        from ..services import arr as arr_svc
        client = arr_svc.clients(conn).get("sonarr")
        if client is None:
            return {"skipped": "Sonarr isn't set up"}
        return arr_sync.sync_guides(conn, client)
    if kind == "boxoffice_sync":
        from . import boxoffice
        return boxoffice.run_sync(conn, progress)
    if kind == "headroom_sync":
        from . import headroom
        return headroom.run_sync(conn, progress)
    if kind == "clear_space":
        from . import boxoffice
        return boxoffice.run_clear_space(conn, job, progress)
    if kind == "backup":
        result = backups.create(cfg.db_path, cfg.data_dir, int(settings.get(conn, "backup.keep")))
        settings.set(conn, "backup.last_run_at", int(time.time()))
        return result
    if kind == "wrapped":
        with db.transaction(conn):
            result = wrapped.refresh(conn, params.get("year"), progress)
            settings.set(conn, "wrapped.last_run_at", int(time.time()))
        return result

    client = activity.plex_client(conn)
    if client is None:
        raise LookupError("Plex is not connected")
    if kind == "library_sync":
        row = conn.execute("SELECT id FROM servers ORDER BY id LIMIT 1").fetchone()
        if row is None:
            raise LookupError("Waiting for the first successful poll of Plex")
        result = sync_libraries(conn, client, row["id"], progress)
        if settings.get(conn, "plex.watched_sync"):
            jobs.ensure(conn, "plex_watched_sync")    # new episodes get their guids, unmarked items clear
        return result
    if kind == "plex_watched_sync":
        from .plex_watched import sync_watched
        return sync_watched(conn, client, progress)
    if kind == "user_sync":
        return sync_users(conn, client, progress)
    raise LookupError(f"Unknown job kind {kind}")


def run_geo(conn, cfg, progress) -> dict:
    result = {}
    if geo.needs_download(cfg.data_dir):
        progress(5, "Downloading the DB-IP city database (about 60 MB)")
        result.update(geo.download(cfg.data_dir))
    progress(60, "Looking up IP addresses")
    result.update(geo.fill(conn, cfg.data_dir))
    settings.set(conn, "geo.last_run_at", int(time.time()))
    return result


CLEARED_RESYNC_S = 120      # Plex's scan of a deleted folder, started by Sonarr, gets this long first


def schedule_due(conn, now: float | None = None) -> list[int]:
    """Queue scheduled jobs that are due. Called from the worker loop."""
    now = now or time.time()
    queued = []
    # Backups: nightly at 03:30 local, Plex or not.
    if backups.nightly_due(conn, now):
        queued.append(jobs.ensure(conn, "backup"))
    # Sonarr / Radarr / SABnzbd snapshots, if any are set up. They don't need Plex.
    from ..services import arr as arr_svc
    if any(arr_svc.configured(conn).values()) and \
            now - (settings.get(conn, "arr.last_sync_at") or 0) >= int(settings.get(conn, "arr.sync_h")) * 3600:
        queued.append(jobs.ensure(conn, "arr_sync"))
    # Box Office: its requests daily, sooner while a deletion is still being followed.
    if settings.get(conn, "boxoffice.url") and settings.get(conn, "boxoffice.token"):
        since = now - (settings.get(conn, "boxoffice.last_sync_at") or 0)
        following = conn.execute("SELECT 1 FROM clearances WHERE status = 'queued' AND batch_url IS NOT NULL "
                                 "LIMIT 1").fetchone()
        if since >= 86400 or (following and since >= 900):
            queued.append(jobs.ensure(conn, "boxoffice_sync"))
    # HeadRoom: what it has converted, every 6 hours.
    from ..services import headroom as headroom_svc
    if headroom_svc.configured(conn) and now - (settings.get(conn, "headroom.last_sync_at") or 0) >= 6 * 3600:
        queued.append(jobs.ensure(conn, "headroom_sync"))
    # TMDB: every 6 hours it reads whatever is due (pinned shows daily, the rest weekly).
    from ..services import tmdb as tmdb_svc
    if tmdb_svc.configured(conn) and now - (settings.get(conn, "tmdb.last_run_at") or 0) >= tmdb_svc.RUN_EVERY_S:
        queued.append(jobs.ensure(conn, "tmdb_sync"))
    if not settings.plex_configured(conn):
        return queued
    if conn.execute("SELECT 1 FROM servers LIMIT 1").fetchone() is None:
        return queued
    every = max(1, int(settings.get(conn, "library.sync_h"))) * 3600
    last_sync = settings.get(conn, "library.last_sync_at") or 0
    # After a deletion through Find space, read the library again once Plex has scanned (Sonarr's Plex
    # connection tells it), so the deleted shows and seasons drop out of Binge too.
    last_clear = conn.execute("SELECT MAX(cleared_at) FROM clearances WHERE status = 'done'").fetchone()[0]
    cleared_since = last_clear and last_clear >= last_sync and now - last_clear >= CLEARED_RESYNC_S
    if now - last_sync >= every or cleared_since:
        queued.append(jobs.ensure(conn, "library_sync"))
    if now - (settings.get(conn, "users.last_sync_at") or 0) >= every:
        queued.append(jobs.ensure(conn, "user_sync"))
    if settings.get(conn, "plex.watched_sync") and now - (settings.get(conn, "plex.watched_last_sync_at") or 0) >= \
            max(1, int(settings.get(conn, "plex.watched_sync_h"))) * 3600:
        queued.append(jobs.ensure(conn, "plex_watched_sync"))
    # Geo: new IPs at most hourly; the database itself refreshes monthly.
    if settings.get(conn, "geo.enabled") and now - (settings.get(conn, "geo.last_run_at") or 0) >= 3600:
        from pathlib import Path
        data_dir = Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent
        if geo.pending(conn) or geo.needs_download(data_dir, now):
            queued.append(jobs.ensure(conn, "geo"))
    # Wrapped: this year's pages, rebuilt daily.
    if now - (settings.get(conn, "wrapped.last_run_at") or 0) >= 86400 and \
            conn.execute("SELECT 1 FROM plays LIMIT 1").fetchone():
        queued.append(jobs.ensure(conn, "wrapped"))
    return queued
