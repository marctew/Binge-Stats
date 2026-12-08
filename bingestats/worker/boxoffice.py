"""Box Office (worker only): its requests into `boxoffice_requests`, and Find space's deletions sent to its
`clear_space` action and followed until they finish (docs/specs/clear-space.md)."""
from __future__ import annotations

import logging
import re
import sqlite3
import time
from datetime import datetime

from .. import db
from ..arr.boxoffice import BoxOfficeClient
from ..arr.client import ArrError
from ..services import clear_space, settings

log = logging.getLogger("bingestats.boxoffice")

CHUNK = 100                 # Box Office takes up to 100 items a call
POLL_S = 5
WAIT_S = 30 * 60            # after this, the job ends; the arr sync follows what's still running


def client(conn: sqlite3.Connection) -> BoxOfficeClient | None:
    url, token = settings.get(conn, "boxoffice.url"), settings.get(conn, "boxoffice.token")
    return BoxOfficeClient(url, token) if url and token else None


def _epoch(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def map_people(conn: sqlite3.Connection, names: list[str]) -> dict[str, int | None]:
    """Box Office name -> Binge user id: the saved map, else a case-insensitive name match."""
    saved = settings.get(conn, "boxoffice.user_map") or {}
    users = {}
    for u in conn.execute("SELECT id, username, friendly_name FROM users"):
        for n in (u["friendly_name"], u["username"]):
            if n:
                users.setdefault(n.casefold(), u["id"])
    out = {}
    for name in names:
        if name in saved:
            out[name] = int(saved[name]) if saved[name] not in (None, "") else None
        else:
            out[name] = users.get(name.casefold())
    return out


def sync_requests(conn: sqlite3.Connection, bo: BoxOfficeClient, now: float | None = None) -> dict:
    now = int(now or time.time())
    items = bo.requests_index("all")
    people = map_people(conn, sorted({i["who"] for i in items if i.get("via") == "person" and i.get("who")}))
    rows = []
    for i in items:
        if i.get("kind") not in ("tv", "film") or not i.get("id"):
            continue
        uid = people.get(i.get("who")) if i.get("via") == "person" else None
        rows.append((i["id"], i["kind"], i.get("title"), i.get("year"), i.get("tvdb_id"), i.get("tmdb_id"),
                     i.get("imdb_id"), i.get("who"), i.get("via") or "api", uid,
                     _epoch(i.get("created_at")) or now, now))
    with db.transaction(conn):
        conn.execute("DELETE FROM boxoffice_requests")
        conn.executemany("INSERT INTO boxoffice_requests (id, kind, title, year, tvdb_id, tmdb_id, imdb_id, who, via, "
                         "user_id, created_at, synced_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    return {"requests": len(rows), "people": len(people)}


def run_sync(conn: sqlite3.Connection, progress=None, now: float | None = None, bo: BoxOfficeClient | None = None) -> dict:
    """The daily read (and Settings' Save and test): the connection, the token's scope, then the requests."""
    now = int(now or time.time())
    bo = bo or client(conn)
    if bo is None:
        return {"skipped": "Box Office isn't set up"}
    try:
        if progress:
            progress(10, "Checking Box Office")
        meta = bo.meta()
        if meta.get("app") != "box-office":
            raise ArrError("That address isn't Box Office")
        if "clear_space" not in {a.get("name") for a in meta.get("actions") or []}:
            raise ArrError("This Box Office can't clear space yet: update it")
        write = bo.can_write()
        if progress:
            progress(40, "Reading requests")
        result = sync_requests(conn, bo, now)
        result["write"] = write
        followed = follow_pending(conn, bo, now)
        if followed:
            result["followed"] = followed
    except ArrError as e:
        settings.set(conn, "boxoffice.status", {"ok": False, "error": str(e), "at": now})
        settings.set(conn, "boxoffice.last_sync_at", now)       # tried: not again until the next round
        raise
    settings.set(conn, "boxoffice.status", {"ok": True, "error": None if write else
                                            "The token is read scope: deleting needs a write token",
                                            "at": now, "requests": result["requests"], "version": meta.get("version"),
                                            "write": write})
    settings.set(conn, "boxoffice.last_sync_at", now)
    return result


# -- deleting --------------------------------------------------------------------------------

def _batch_id(url: str | None) -> int | None:
    m = re.search(r"/batches/(\d+)$", url or "")
    return int(m.group(1)) if m else None


def _record(conn: sqlite3.Connection, ids: list[int], batch: dict, now: int) -> int:
    """Write a batch's per-item results to the clearances rows they came from (same order). Returns how many
    are settled."""
    settled = 0
    with db.transaction(conn):
        for cid, item in zip(ids, batch.get("items") or []):
            status = item.get("status")
            if status == "done":
                conn.execute("UPDATE clearances SET status = 'done', freed_bytes = ?, message = ?, cleared_at = ? "
                             "WHERE id = ? AND status = 'queued'", (item.get("freed_bytes"), item.get("message"), now,
                                                                    cid))
                settled += 1
            elif status == "failed":
                conn.execute("UPDATE clearances SET status = 'failed', message = ? WHERE id = ? AND status = 'queued'",
                             (item.get("message") or "Failed", cid))
                settled += 1
            else:
                conn.execute("UPDATE clearances SET message = ? WHERE id = ? AND status = 'queued'",
                             ("Deleting…" if status == "running" else "Waiting in Box Office", cid))
    return settled


def run_clear_space(conn: sqlite3.Connection, job: dict, progress=None, *, bo: BoxOfficeClient | None = None,
                    sleep=time.sleep, clock=time.time) -> dict:
    bo = bo or client(conn)
    if bo is None:
        raise LookupError("Box Office isn't set up")
    items = clear_space.boxoffice_items(conn, job["id"])
    chunks = [items[i:i + CHUNK] for i in range(0, len(items), CHUNK)]
    reason = job["params"].get("reason") or "Find space"
    batches = []
    for n, chunk in enumerate(chunks, 1):
        key = f"binge-job-{job['id']}" if len(chunks) == 1 else f"binge-job-{job['id']}-{n}"
        body = {"reason": reason if len(chunks) == 1 else f"{reason} ({n} of {len(chunks)})",
                "items": [{k: v for k, v in i.items() if k != "_id"} for i in chunk]}
        try:
            answer = bo.clear_space(body, key)
        except ArrError as e:
            with db.transaction(conn):
                for i in chunk:
                    conn.execute("UPDATE clearances SET status = 'failed', message = ? WHERE id = ? AND status = 'queued'",
                                 (f"Not sent to Box Office: {e}", i["_id"]))
            continue
        res = answer.get("result") or {}
        url = res.get("url")
        with db.transaction(conn):
            for i in chunk:
                conn.execute("UPDATE clearances SET batch_url = ?, message = ? WHERE id = ?",
                             (url, "Sent to Box Office", i["_id"]))
        batches.append((res.get("batch_id"), [i["_id"] for i in chunk]))
    total = len(items)
    deadline = clock() + WAIT_S
    open_batches = list(batches)
    while open_batches:
        settled = 0
        still = []
        for bid, ids in open_batches:
            try:
                b = bo.batch(bid)
            except ArrError as e:
                log.warning("Box Office batch %s: %s", bid, e)
                still.append((bid, ids))
                continue
            settled_here = _record(conn, ids, b, int(clock()))
            settled += settled_here
            if b.get("state") != "finished":
                still.append((bid, ids))
        open_batches = still
        done = conn.execute("SELECT COUNT(*) FROM clearances WHERE job_id = ? AND status != 'queued'",
                            (job["id"],)).fetchone()[0]
        if progress:
            progress(int(done / max(1, total) * 100), f"{done} of {total} done")
        if not open_batches or clock() >= deadline:
            break
        sleep(POLL_S)
    rows = conn.execute("SELECT status, COUNT(*) n, SUM(COALESCE(freed_bytes, 0)) b FROM clearances WHERE job_id = ? "
                        "GROUP BY status", (job["id"],)).fetchall()
    counts = {r["status"]: r["n"] for r in rows}
    freed = sum(r["b"] or 0 for r in rows)
    if counts.get("queued"):
        with db.transaction(conn):
            conn.execute("UPDATE clearances SET message = 'Still running in Box Office; checked again with the next "
                         "read' WHERE job_id = ? AND status = 'queued' AND batch_url IS NOT NULL", (job["id"],))
    return {"items": total, "done": counts.get("done", 0), "failed": counts.get("failed", 0),
            "running": counts.get("queued", 0), "freed_bytes": freed,
            "batches": [b for b, _ in batches]}


def follow_pending(conn: sqlite3.Connection, bo: BoxOfficeClient, now: float | None = None) -> int:
    """Clearances sent to Box Office but not settled when their job ended: ask again."""
    now = int(now or time.time())
    by_batch: dict[tuple, list] = {}
    for r in conn.execute("SELECT id, job_id, batch_url FROM clearances WHERE status = 'queued' "
                          "AND batch_url IS NOT NULL ORDER BY id"):
        if r["job_id"] in _running_jobs(conn):
            continue
        by_batch.setdefault((r["job_id"], r["batch_url"]), []).append(r["id"])
    settled = 0
    for (_job, url), ids in by_batch.items():
        bid = _batch_id(url)
        if bid is None:
            continue
        try:
            settled += _record(conn, ids, bo.batch(bid), now)
        except ArrError as e:
            log.warning("Box Office batch %s: %s", bid, e)
    return settled


def _running_jobs(conn: sqlite3.Connection) -> set[int]:
    return {r[0] for r in conn.execute("SELECT id FROM jobs WHERE kind = 'clear_space' AND status IN ('queued', 'running')")}


def unsent_after_restart(conn: sqlite3.Connection) -> int:
    """Clearances of a job the worker died in before Box Office answered: failed, so they can be listed again.
    Box Office may have had the call, so the message says to look there."""
    cur = conn.execute("UPDATE clearances SET status = 'failed', message = 'Binge Stats restarted before Box Office "
                       "answered. Check Batches in Box Office before trying again.' "
                       "WHERE status = 'queued' AND batch_url IS NULL AND job_id IN "
                       "(SELECT id FROM jobs WHERE status = 'failed')")
    return cur.rowcount

