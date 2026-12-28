"""Home Assistant over MQTT (SPEC.md section 14).

Design Uniformity's du_mqtt.py keeps the connection, on its own thread with its own database connections. This says what
Home Assistant should see (`messages`) and what the "stop streams" buttons do. The worker calls `HomeAssistant.look()`
after each poll, so a change goes out straight away.

Topics, with base = mqtt.base_topic:
  {base}/status           online / offline (retained, LWT)
  {base}/state            server-wide counts as JSON
  {base}/sessions         {"sessions": [...]} attributes for Active streams
  {base}/user/{id}        one tracked user's now-watching JSON
  {base}/user/{id}/pins   their next pinned episode, and how many pinned shows are waiting
  {base}/cmd/stop_user/{id}   button press -> stop that user's streams

Home Assistant knows an entity by its unique_id and topics: tests/ha_discovery.json holds them still.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Callable

from .. import __version__, db
from ..du_mqtt import Bridge, Broker
from ..services import activity, alerts, settings, stats

log = logging.getLogger("bingestats.mqtt")

LOOK_EVERY_S = 60     # the worker asks sooner, after each poll
PINS_EVERY_S = 60     # next pinned / pinned ready are worked out at most this often
PAYLOAD_PRESS = "PRESS"

# key, name, component, extra discovery fields
SERVER_ENTITIES: list[tuple[str, str, str, dict]] = [
    ("active_streams", "Active streams", "sensor",
     {"value_template": "{{ value_json.streams }}", "unit_of_measurement": "streams", "state_class": "measurement",
      "icon": "mdi:play-network", "json_attributes_topic": "{base}/sessions"}),
    ("transcodes", "Transcodes", "sensor",
     {"value_template": "{{ value_json.transcode }}", "unit_of_measurement": "streams", "state_class": "measurement",
      "icon": "mdi:cog-transfer"}),
    ("direct_plays", "Direct plays", "sensor",
     {"value_template": "{{ value_json.direct_play }}", "unit_of_measurement": "streams",
      "state_class": "measurement", "icon": "mdi:play-circle"}),
    ("direct_streams", "Direct streams", "sensor",
     {"value_template": "{{ value_json.direct_stream }}", "unit_of_measurement": "streams",
      "state_class": "measurement", "icon": "mdi:play-circle-outline"}),
    ("bandwidth", "Bandwidth", "sensor",
     {"value_template": "{{ value_json.bandwidth_mbps }}", "unit_of_measurement": "Mbit/s",
      "device_class": "data_rate", "state_class": "measurement", "suggested_display_precision": 1}),
    ("bandwidth_lan", "Bandwidth LAN", "sensor",
     {"value_template": "{{ value_json.lan_mbps }}", "unit_of_measurement": "Mbit/s",
      "device_class": "data_rate", "state_class": "measurement", "suggested_display_precision": 1}),
    ("bandwidth_wan", "Bandwidth WAN", "sensor",
     {"value_template": "{{ value_json.wan_mbps }}", "unit_of_measurement": "Mbit/s",
      "device_class": "data_rate", "state_class": "measurement", "suggested_display_precision": 1}),
    ("plex", "Plex server", "binary_sensor",
     {"value_template": "{{ 'ON' if value_json.plex_up else 'OFF' }}", "device_class": "connectivity"}),
    ("plays_today", "Plays today", "sensor",
     {"value_template": "{{ value_json.plays_today }}", "unit_of_measurement": "plays",
      "state_class": "total_increasing", "icon": "mdi:counter"}),
    ("watch_time_today", "Watch time today", "sensor",
     {"value_template": "{{ value_json.watch_hours_today }}", "unit_of_measurement": "h",
      "device_class": "duration", "state_class": "total_increasing", "suggested_display_precision": 1}),
    ("alerts", "Unacknowledged alerts", "sensor",
     {"value_template": "{{ value_json.alerts }}", "unit_of_measurement": "alerts", "state_class": "measurement",
      "icon": "mdi:alert-circle-outline"}),
]

def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_") or "bingestats"


def _mbps(kbps: int) -> float:
    return round((kbps or 0) / 1000, 1)


def _display_title(s) -> str:
    if s.media_type == "episode" and s.grandparent_title:
        code = ""
        if s.season_index is not None and s.episode_index is not None:
            code = f" S{s.season_index:02d}E{s.episode_index:02d}"
        return f"{s.grandparent_title}{code}"
    if s.media_type == "track" and s.grandparent_title:
        return f"{s.grandparent_title} – {s.title}"
    return f"{s.title} ({s.year})" if s.title and s.year else (s.title or "Unknown")


def user_name(row) -> str:
    return row["friendly_name"] or row["username"] or f"User {row['id']}"


# -- state ----------------------------------------------------------------------------

def server_state(conn: sqlite3.Connection, active: list, now: float) -> dict:
    t = activity.totals(active)
    srv = conn.execute("SELECT is_up FROM servers ORDER BY id LIMIT 1").fetchone()
    today = stats.summary(conn, stats.make_range(conn, preset="today", now=now))
    return {
        "streams": t["streams"], "transcode": t["transcode"], "direct_play": t["direct_play"],
        "direct_stream": t["direct_stream"], "bandwidth_mbps": _mbps(t["bandwidth_kbps"]),
        "lan_mbps": _mbps(t["lan_kbps"]), "wan_mbps": _mbps(t["wan_kbps"]),
        "plex_up": bool(srv and srv["is_up"]),
        "plays_today": today["plays"], "watch_hours_today": round(today["watch_time_s"] / 3600, 2),
        "alerts": alerts.unacked_count(conn),
        **_downloads(conn),
    }


def _downloads(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT info FROM arr_status WHERE app = 'sabnzbd'").fetchone()
    q = (json.loads(row["info"]) if row else {}).get("queue") or {}
    return {"download_items": q.get("items", 0), "download_mbps": round((q.get("kbps") or 0) * 8 / 1000, 1),
            "download_status": q.get("status") or "Idle"}


# Shown only when SABnzbd is connected (key, name, extra discovery fields).
SAB_ENTITIES = [
    ("download_queue", "Download queue", {"value_template": "{{ value_json.download_items }}",
                                          "unit_of_measurement": "items", "state_class": "measurement",
                                          "icon": "mdi:download"}),
    ("download_speed", "Download speed", {"value_template": "{{ value_json.download_mbps }}",
                                          "unit_of_measurement": "Mbit/s", "device_class": "data_rate",
                                          "state_class": "measurement", "suggested_display_precision": 1}),
]


def _session_attrs(a) -> dict:
    s = a.session
    return {"user": a.user_name, "title": _display_title(s), "state": a.state, "decision": s.stream.decision,
            "player": s.player_title or s.product, "progress": round(a.progress_pct)}


def pins_state(conn: sqlite3.Connection, user_id: int, now: float) -> dict:
    """Next pinned episode, and how many pinned shows have something waiting (Calendar → Ready), for
    one person's two sensors."""
    from ..services import pin_lists, pins
    nxt = pins.next_up(conn, user_id, now)
    waiting = pin_lists.ready(conn, user_id, now)
    code = lambda s, e: f"S{int(s):02d}E{int(e):02d}" if s is not None and e is not None else ""  # noqa: E731
    return {"next": f"{nxt['show']} {code(nxt['season'], nxt['episode'])}".strip() if nxt else "none",
            "next_attrs": {"air_at": datetime.fromtimestamp(nxt["air_at"], timezone.utc).isoformat() if nxt else None,
                           "title": nxt.get("title") if nxt else None, "state": nxt["state"] if nxt else None},
            "ready": len(waiting),
            "ready_attrs": {"shows": [f"{w['show']} · next {w['next_code']} ({w['waiting']} waiting)" for w in waiting[:20]]}}


def user_state(user_id: int, active: list) -> dict:
    mine = [a for a in active if a.user_id == user_id]
    if not mine:
        return {"state": "idle", "streams": 0, "sessions": []}
    # the one they're actually watching: playing beats paused, then the newest
    lead = sorted(mine, key=lambda a: (a.state == "playing", a.started_at))[-1]
    return {"state": _display_title(lead.session)[:250], "streams": len(mine),
            "progress": round(lead.progress_pct), "player": lead.session.player_title or lead.session.product,
            "decision": lead.session.stream.decision, "playback": lead.state,
            "sessions": [_session_attrs(a) for a in mine]}


# -- discovery ------------------------------------------------------------------------

def discovery(cfg: dict, users: list, server_name: str | None, sab: bool = False) -> dict[str, str]:
    """Every discovery topic -> config payload for the current settings."""
    base, prefix = cfg["mqtt.base_topic"], cfg["mqtt.discovery_prefix"]
    node = _slug(base)
    device = {"identifiers": [node], "name": "Binge Stats", "manufacturer": "Binge Stats",
              "model": server_name or "Plex", "sw_version": __version__}
    common = {"availability_topic": f"{base}/status", "device": device}
    out: dict[str, str] = {}
    for key, name, comp, extra in SERVER_ENTITIES:
        conf = {"name": name, "unique_id": f"{node}_{key}", "default_entity_id": f"{comp}.binge_stats_{key}",
                "state_topic": f"{base}/state", **common}
        conf.update({k: (v.format(base=base) if isinstance(v, str) and "{base}" in v else v) for k, v in extra.items()})
        out[f"{prefix}/{comp}/{node}/{key}/config"] = json.dumps(conf, sort_keys=True)
    if sab:
        for key, name, extra in SAB_ENTITIES:
            out[f"{prefix}/sensor/{node}/{key}/config"] = json.dumps({"name": name, "unique_id": f"{node}_{key}", "default_entity_id": f"sensor.binge_stats_{key}",
                                     "state_topic": f"{base}/state", **common, **extra}, sort_keys=True)
    for u in users:
        uid, name = u["id"], user_name(u)
        out[f"{prefix}/sensor/{node}/user_{uid}_watching/config"] = json.dumps({
            "name": f"{name} watching", "unique_id": f"{node}_user_{uid}_watching",
            "default_entity_id": f"sensor.binge_stats_{_slug(name)}_watching", "icon": "mdi:television-play",
            "state_topic": f"{base}/user/{uid}", "value_template": "{{ value_json.state }}",
            "json_attributes_topic": f"{base}/user/{uid}", **common}, sort_keys=True)
        pins_topic = f"{base}/user/{uid}/pins"
        out[f"{prefix}/sensor/{node}/user_{uid}_next_pinned/config"] = json.dumps({
            "name": f"{name} next pinned", "unique_id": f"{node}_user_{uid}_next_pinned",
            "default_entity_id": f"sensor.binge_stats_{_slug(name)}_next_pinned", "icon": "mdi:calendar-star",
            "state_topic": pins_topic, "value_template": "{{ value_json.next }}",
            "json_attributes_topic": pins_topic, "json_attributes_template": "{{ value_json.next_attrs | tojson }}",
            **common}, sort_keys=True)
        out[f"{prefix}/sensor/{node}/user_{uid}_pinned_ready/config"] = json.dumps({
            "name": f"{name} pinned ready", "unique_id": f"{node}_user_{uid}_pinned_ready",
            "default_entity_id": f"sensor.binge_stats_{_slug(name)}_pinned_ready", "icon": "mdi:television-classic",
            "state_topic": pins_topic, "value_template": "{{ value_json.ready }}", "state_class": "measurement",
            "unit_of_measurement": "shows",
            "json_attributes_topic": pins_topic, "json_attributes_template": "{{ value_json.ready_attrs | tojson }}",
            **common}, sort_keys=True)
        out[f"{prefix}/button/{node}/user_{uid}_stop/config"] = json.dumps({
            "name": f"Stop {name}'s streams", "unique_id": f"{node}_user_{uid}_stop",
            "default_entity_id": f"button.binge_stats_stop_{_slug(name)}", "icon": "mdi:stop-circle-outline",
            "command_topic": f"{base}/cmd/stop_user/{uid}", "payload_press": PAYLOAD_PRESS, **common},
            sort_keys=True)
    return out


# -- the connection -------------------------------------------------------------------

def tracked_users(conn: sqlite3.Connection) -> list:
    ids = settings.get(conn, "mqtt.tracked_users")
    return conn.execute("SELECT id, username, friendly_name FROM users WHERE id IN (%s) ORDER BY id"
                        % ",".join("?" * len(ids)), ids).fetchall() if ids else []


def messages(conn: sqlite3.Connection, base: str, pins: Callable[[sqlite3.Connection, int], dict]) -> dict:
    """Everything Home Assistant should have now, as {topic: payload}."""
    from ..services import arr
    cfg = {**settings.get_many(conn, "mqtt."), "mqtt.base_topic": base}      # this connection's, not one just saved
    users = tracked_users(conn)
    srv = conn.execute("SELECT name FROM servers ORDER BY id LIMIT 1").fetchone()
    active = activity.list_active(conn)
    out = {**discovery(cfg, users, srv["name"] if srv else None, sab=arr.configured(conn).get("sabnzbd", False)),
           f"{base}/state": server_state(conn, active, time.time()),
           f"{base}/sessions": {"sessions": [_session_attrs(a) for a in active]}}
    live, once = {u["id"] for u in users}, set(cfg["mqtt.published_users"])
    for uid in once - live:                  # no longer tracked: what they were watching goes from the broker too
        out[f"{base}/user/{uid}"] = out[f"{base}/user/{uid}/pins"] = ""
    for uid in live:
        out[f"{base}/user/{uid}"] = user_state(uid, active)
        out[f"{base}/user/{uid}/pins"] = pins(conn, uid)
    if live - once:
        settings.set(conn, "mqtt.published_users", once | live)
    return out


def link(db_path, base: str, stop_user: Callable[[sqlite3.Connection, int], int]) -> Bridge:
    """The connection for one base topic, ready to start()."""
    def inside(what):
        def call(*args):
            conn = db.connect(db_path)
            try:
                return what(conn, *args)
            finally:
                conn.close()
        return call

    def broker(conn):
        cfg = settings.get_many(conn, "mqtt.")
        if not cfg["mqtt.enabled"]:
            return None
        return Broker(cfg["mqtt.host"], cfg["mqtt.port"], cfg["mqtt.username"], cfg["mqtt.password"], cfg["mqtt.tls"])

    worked_out: dict[int, tuple[float, dict]] = {}

    def pins(conn, uid):
        at, got = worked_out.get(uid, (0.0, {}))
        if not got or time.time() - at >= PINS_EVERY_S:
            worked_out[uid] = (time.time(), got := pins_state(conn, uid, time.time()))
        return got

    def command(conn, topic, _payload):
        uid = topic.rsplit("/", 1)[1]
        if not uid.isdigit() or int(uid) not in {u["id"] for u in tracked_users(conn)}:
            log.warning("ignoring a stop press for user %s (not tracked)", uid)
            return
        try:
            log.info("HA stop button: stopped %d stream(s) for user %s", stop_user(conn, int(uid)), uid)
        except Exception as e:  # noqa: BLE001 - Plex being down isn't worth a traceback
            log.warning("HA stop button for user %s failed: %s", uid, e)

    return Bridge(f"bingestats-{_slug(base)}", broker=inside(broker), messages=inside(lambda c: messages(c, base, pins)),
                  command=inside(command), available=f"{base}/status", subscribe=[f"{base}/cmd/stop_user/+"],
                  every=LOOK_EVERY_S, known=(inside(lambda c: settings.get(c, "mqtt.published")),
                                             inside(lambda c, topics: settings.set(c, "mqtt.published", topics))),
                  on_status=inside(lambda c, status: settings.set(c, "mqtt.status", status)))


class HomeAssistant:
    """The bridge for the base topic in Settings, replaced when that changes: every topic hangs off it."""

    def __init__(self, db_path, stop_user: Callable[[sqlite3.Connection, int], int]):
        self.db_path, self.stop_user = db_path, stop_user
        self.base: str | None = None
        self.bridge: Bridge | None = None

    def look(self, conn: sqlite3.Connection) -> None:
        """After each poll: send what has changed."""
        base = settings.get(conn, "mqtt.base_topic")
        if base == self.base:
            self.bridge.wake()
            return
        self.close()
        self.base, self.bridge = base, link(self.db_path, base, self.stop_user).start()

    def close(self) -> None:
        if self.bridge is not None:
            self.bridge.stop()
