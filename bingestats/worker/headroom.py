"""HeadRoom (worker only): what it has converted, into `headroom_conversions` (services/headroom.py reads it)."""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone

from .. import db
from ..arr.client import ArrError
from ..arr.headroom import HeadroomClient
from ..services import settings
from ..services.headroom import file_key

OVERLAP_S = 86400        # read a day again each time, so nothing that landed out of order is missed


def client(conn: sqlite3.Connection) -> HeadroomClient | None:
    url, token = settings.get(conn, "headroom.url"), settings.get(conn, "headroom.token")
    return HeadroomClient(url, token) if url and token else None


def _epoch(iso: str | None) -> int:
    try:
        return int(datetime.fromisoformat((iso or "").replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def sync(conn: sqlite3.Connection, hr: HeadroomClient) -> dict:
    """New conversions since the last one we have. Failed ones, and ones HeadRoom can't place, are left out."""
    last = conn.execute("SELECT MAX(at) FROM headroom_conversions").fetchone()[0]
    since = datetime.fromtimestamp(last - OVERLAP_S, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if last else None
    rows = []
    for i in hr.conversions(since):
        m = i.get("meta") or {}
        key = file_key(m.get("path"))
        if m.get("state") == "converted" and key and i.get("id"):
            rows.append((str(i["id"]), _epoch(i.get("at")), key, m.get("old_bytes"), m.get("new_bytes"),
                         m.get("saved_bytes")))
    with db.transaction(conn):
        conn.executemany("INSERT OR REPLACE INTO headroom_conversions (id, at, file_key, old_bytes, new_bytes, "
                         "saved_bytes) VALUES (?, ?, ?, ?, ?, ?)", rows)
    return {"read": len(rows), "conversions": conn.execute("SELECT COUNT(*) FROM headroom_conversions").fetchone()[0]}


def run_sync(conn: sqlite3.Connection, progress=None, now: float | None = None,
             hr: HeadroomClient | None = None) -> dict:
    """The regular read, and Settings' Save and test."""
    now = int(now or time.time())
    hr = hr or client(conn)
    if hr is None:
        return {"skipped": "HeadRoom isn't set up"}
    try:
        if progress:
            progress(10, "Checking HeadRoom")
        meta = hr.meta()
        if meta.get("app") != "headroom":
            raise ArrError("That address isn't HeadRoom")
        if "conversions" not in {f.get("name") for f in meta.get("feeds") or []}:
            raise ArrError("This HeadRoom doesn't list its conversions yet: update it")
        if progress:
            progress(40, "Reading conversions")
        result = sync(conn, hr)
    except ArrError as e:
        settings.set(conn, "headroom.status", {"ok": False, "error": str(e), "at": now})
        settings.set(conn, "headroom.last_sync_at", now)       # tried: not again until the next round
        raise
    settings.set(conn, "headroom.status", {"ok": True, "error": None, "at": now, "version": meta.get("version"),
                                           "conversions": result["conversions"]})
    settings.set(conn, "headroom.last_sync_at", now)
    return result
