"""Which library files HeadRoom has already converted, and what that saved.

HeadRoom gives each file's path inside its media folder ("TV/Show/S01E01.mkv"); Plex gives the full path as its own
container sees it ("/media/TV/Show/S01E01.mkv"). So a file is the same one when HeadRoom's path is the end of Plex's.
The extension is left out: a conversion can change it. A file converted twice counts once, with both savings.
"""
from __future__ import annotations

import re
import sqlite3
from urllib.parse import urlencode

from . import settings


def file_key(path: str | None) -> str | None:
    """A path to compare: lower case, forward slashes, no extension. None for a bare file name, which could be
    anyone's."""
    parts = [p for p in (path or "").replace("\\", "/").split("/") if p]
    if len(parts) < 2:
        return None
    stem, dot, ext = parts[-1].rpartition(".")
    if dot and stem and len(ext) <= 4:
        parts[-1] = stem
    return "/".join(parts).lower()


def configured(conn: sqlite3.Connection) -> bool:
    return bool(settings.get(conn, "headroom.url") and settings.get(conn, "headroom.token"))


class Conversions:
    """What HeadRoom has done, ready to look files up in."""

    def __init__(self, conn: sqlite3.Connection):
        self._saved: dict[str, int] = {}
        if not configured(conn):
            return
        for r in conn.execute("SELECT file_key, SUM(saved_bytes) AS saved FROM headroom_conversions GROUP BY file_key"):
            self._saved[r["file_key"]] = r["saved"] or 0

    def __bool__(self) -> bool:
        return bool(self._saved)

    def saved(self, file_path: str | None) -> int | None:
        """Bytes saved on this file, or None if HeadRoom hasn't converted it."""
        key = file_key(file_path) if self._saved else None
        while key and "/" in key:
            if key in self._saved:
                return self._saved[key]
            key = key.split("/", 1)[1]
        return None


def summary(conn: sqlite3.Connection) -> dict | None:
    """Files converted and bytes saved, all time. None when HeadRoom isn't set up."""
    if not configured(conn):
        return None
    r = conn.execute("SELECT COUNT(DISTINCT file_key) AS files, SUM(saved_bytes) AS saved FROM headroom_conversions").fetchone()
    return {"files": r["files"], "saved": r["saved"] or 0}


def base_url(conn: sqlite3.Connection) -> str:
    """HeadRoom's address for a person's browser: the public one if it's set. "" when HeadRoom isn't set up."""
    if not configured(conn):
        return ""
    return (settings.get(conn, "headroom.link_url") or settings.get(conn, "headroom.url")).rstrip("/")


def search_for(file_path: str | None, whole_show: bool = False) -> str | None:
    """What to type into HeadRoom's search, which looks in the path: the file's name, or its show's folder. Not the
    title, which can hold characters a file name can't."""
    parts = [p for p in (file_path or "").replace("\\", "/").split("/") if p]
    if whole_show:
        folders = parts[:-1]
        if folders and re.match(r"(season|series|specials|s\d)", folders[-1], re.I) and len(folders) > 1:
            folders.pop()
        return folders[-1] if folders else None
    return (parts[-1].rpartition(".")[0] or parts[-1]) if parts else None


def files_url(conn: sqlite3.Connection, search: str | None) -> str | None:
    """HeadRoom's Files page, searched for this."""
    base = base_url(conn)
    return f"{base}/files?{urlencode({'q': search})}" if base and search else None
