"""Home Assistant over MQTT (SPEC.md section 14), with a fake paho client under Design Uniformity's du_mqtt.py."""
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from bingestats import du_mqtt
from bingestats.services import homeassistant, settings
from bingestats.worker import mqtt
from bingestats.worker.poller import Poller

SAVED = Path(__file__).parent / "ha_discovery.json"


class FakeMqtt:
    instances: list = []

    def __init__(self, client_id):
        self.client_id = client_id
        self.published: list[tuple[str, str, bool]] = []
        self.subscribed: list[str] = []
        self.will = self.auth = self.target = None
        self.tls = self.running = False
        FakeMqtt.instances.append(self)

    def will_set(self, topic, payload, qos=0, retain=False):
        self.will = (topic, payload, retain)

    def username_pw_set(self, u, p):
        self.auth = (u, p)

    def tls_set(self):
        self.tls = True

    def reconnect_delay_set(self, **kw):
        pass

    def connect_async(self, host, port, keepalive=60):
        self.target = (host, port)

    def loop_start(self):
        self.running = True

    def loop_stop(self):
        self.running = False

    def disconnect(self):
        pass

    def subscribe(self, topics):
        self.subscribed += [t for t, _qos in topics]

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload, retain))
        return SimpleNamespace(wait_for_publish=lambda timeout: None)

    # test helpers
    def connect_ok(self):
        self.on_connect(self, None, {}, SimpleNamespace(is_failure=False), None)

    def deliver(self, topic, payload=b"PRESS", retain=False):
        self.on_message(self, None, SimpleNamespace(topic=topic, payload=payload, retain=retain))

    def last(self, topic):
        found = [p for t, p, _r in self.published if t == topic]
        return found[-1] if found else None

    def topics(self):
        return [t for t, _p, _r in self.published]


@pytest.fixture(autouse=True)
def fake_paho(monkeypatch):
    FakeMqtt.instances = []
    monkeypatch.setattr(du_mqtt, "make_client", FakeMqtt)


@pytest.fixture
def stopped():
    return []


@pytest.fixture
def db_path(conn):
    return conn.execute("PRAGMA database_list").fetchone()["file"]


@pytest.fixture
def bridge(db_path, stopped):
    b = mqtt.link(db_path, "bingestats", lambda conn, uid: stopped.append(uid) or 2)

    def look():
        """A pass of its thread."""
        b.once()
        b._tell()
    b.look = look
    return b


@pytest.fixture
def join(bridge):
    """Connects, and sends everything once. Returns the fake client."""
    def go():
        bridge.look()
        c = FakeMqtt.instances[-1]
        c.connect_ok()
        bridge.look()
        return c
    return go


def enable(conn, **extra):
    settings.set(conn, "mqtt.enabled", True)
    settings.set(conn, "mqtt.host", "192.168.4.121")
    for k, v in extra.items():
        settings.set(conn, f"mqtt.{k}", v)


def add_kid(conn):
    conn.execute("INSERT INTO users (id, username, share_salt) VALUES (7, 'kid', 's')")


@pytest.fixture
def live(conn, plex, clock, tmp_path):
    """Two sessions playing (alice direct play on LAN, bob transcoding on WAN)."""
    plex.play("sessions_direct_play.json", "sessions_transcode.json")
    Poller(conn, plex, clock=clock, data_dir=tmp_path).poll_once()
    return conn


def test_it_sees_the_same_entities(monkeypatch):
    """ha_discovery.json is what was sent before du_mqtt.py. Ids, topics and names must stay as they are, or Home Assistant
    loses their history."""
    monkeypatch.setattr(mqtt, "__version__", "1.2.3")
    sent = mqtt.discovery({"mqtt.base_topic": "bingestats", "mqtt.discovery_prefix": "homeassistant"},
                          [{"id": 7, "username": "kid", "friendly_name": "Ollie Test"}], "Test Plex", sab=True)
    assert {t: json.loads(p) for t, p in sent.items()} == json.loads(SAVED.read_text(encoding="utf-8"))


def test_off_by_default(conn, bridge):
    assert settings.get(conn, "mqtt.status") == "Switched off"
    bridge.look()
    assert FakeMqtt.instances == [] and settings.get(conn, "mqtt.status") == "Switched off"


def test_connects_with_lwt_auth_and_tls(conn, bridge):
    enable(conn, username="bingestats", password="pw", tls=True, port=8883)
    bridge.look()
    [c] = FakeMqtt.instances
    assert c.target == ("192.168.4.121", 8883) and c.auth == ("bingestats", "pw") and c.tls and c.running
    assert c.will == ("bingestats/status", "offline", True)
    assert settings.get(conn, "mqtt.status").startswith("Connecting")
    c.connect_ok()
    assert c.subscribed == ["bingestats/cmd/stop_user/+"] and c.last("bingestats/status") == "online"
    bridge.look()
    assert settings.get(conn, "mqtt.status") == "Connected"


def test_discovery_and_state(live, join):
    enable(live)
    c = join()
    configs = {t: json.loads(p) for t, p, r in c.published if t.endswith("/config")}
    assert all(r for t, _p, r in c.published)                       # everything retained
    assert configs["homeassistant/sensor/bingestats/active_streams/config"]["device"]["model"] == "Test Plex"
    assert len({c["unique_id"] for c in configs.values()}) == len(configs) == 11   # no users tracked yet

    state = json.loads(c.last("bingestats/state"))
    assert state["streams"] == 2 and state["transcode"] == 1 and state["direct_play"] == 1
    assert state["bandwidth_mbps"] == pytest.approx(14.7) and state["wan_mbps"] == pytest.approx(9.2)
    assert state["plex_up"] is True and state["alerts"] == 0 and state["plays_today"] == 0
    sessions = json.loads(c.last("bingestats/sessions"))["sessions"]
    assert {s["user"] for s in sessions} == {"alice", "bob"}


def test_publishes_only_what_changed(live, bridge, join):
    enable(live)
    c = join()
    n = len(c.published)
    bridge.look()
    assert len(c.published) == n
    live.execute("INSERT INTO alerts (created_at, kind, detail) VALUES (1, 'server_down', '{}')")
    bridge.look()
    assert c.topics()[n:] == ["bingestats/state"] and json.loads(c.last("bingestats/state"))["alerts"] == 1


def test_tracked_users_get_sensor_and_button_and_are_removed(live, bridge, join, db_path):
    conn = live
    enable(conn, tracked_users=[1001])
    conn.execute("UPDATE users SET friendly_name = 'Sarah' WHERE id = 1001")
    c = join()
    sensor = json.loads(c.last("homeassistant/sensor/bingestats/user_1001_watching/config"))
    button = json.loads(c.last("homeassistant/button/bingestats/user_1001_stop/config"))
    assert sensor["name"] == "Sarah watching" and sensor["state_topic"] == "bingestats/user/1001"
    assert button["name"] == "Stop Sarah's streams" and button["command_topic"] == "bingestats/cmd/stop_user/1001"
    watching = json.loads(c.last("bingestats/user/1001"))
    assert watching["state"] == "The Jury: Murder Trial S03E02" and watching["decision"] == "direct_play"
    assert watching["streams"] == 1 and 0 <= watching["progress"] <= 100
    assert json.loads(c.last("bingestats/user/1001/pins"))["next"] == "none"

    def gone(client):
        return [client.last(t) for t in ("homeassistant/sensor/bingestats/user_1001_watching/config",
                                         "homeassistant/sensor/bingestats/user_1001_next_pinned/config",
                                         "homeassistant/sensor/bingestats/user_1001_pinned_ready/config",
                                         "homeassistant/button/bingestats/user_1001_stop/config",
                                         "bingestats/user/1001", "bingestats/user/1001/pins")] == [""] * 6
    settings.set(conn, "mqtt.tracked_users", [])
    before = settings.get(conn, "mqtt.published")
    after = mqtt.link(db_path, "bingestats", None)          # untracked while the worker was stopped: gone when it's back
    after.once()
    FakeMqtt.instances[-1].connect_ok()
    after.once()
    assert gone(FakeMqtt.instances[-1])
    settings.set(conn, "mqtt.published", before)
    bridge.look()                                           # and at once while it's running
    assert gone(c) and not any("user_1001" in t for t in settings.get(conn, "mqtt.published"))
    settings.set(conn, "mqtt.tracked_users", [1001])
    bridge.look()
    assert json.loads(c.last("bingestats/user/1001"))["streams"] == 1


def test_sabnzbd_sensors_come_and_go(conn, bridge, join, monkeypatch):
    from bingestats.services import arr
    enable(conn)
    c = join()
    topic = "homeassistant/sensor/bingestats/download_queue/config"
    assert c.last(topic) is None
    real = arr.configured
    monkeypatch.setattr(arr, "configured", lambda conn: {**real(conn), "sabnzbd": True})
    bridge.look()
    assert json.loads(c.last(topic))["unit_of_measurement"] == "items"
    monkeypatch.setattr(arr, "configured", real)
    bridge.look()
    assert c.last(topic) == ""


def test_pins_are_worked_out_once_a_minute(conn, bridge, join, monkeypatch):
    add_kid(conn)
    enable(conn, tracked_users=[7])
    asked = []
    monkeypatch.setattr(mqtt, "pins_state", lambda conn, uid, now: asked.append(uid) or {"next": "none", "ready": len(asked)})
    c = join()
    bridge.look()
    assert asked == [7]
    later = time.time() + 61
    monkeypatch.setattr(mqtt.time, "time", lambda: later)
    bridge.look()
    assert asked == [7, 7] and json.loads(c.last("bingestats/user/7/pins"))["ready"] == 2


def test_idle_user(conn, join):
    add_kid(conn)
    enable(conn, tracked_users=[7])
    assert json.loads(join().last("bingestats/user/7")) == {"state": "idle", "streams": 0, "sessions": []}


def test_stop_button_only_for_tracked_users(conn, bridge, join, stopped):
    add_kid(conn)
    enable(conn, tracked_users=[7])
    c = join()
    for topic in ("bingestats/cmd/stop_user/7", "bingestats/cmd/stop_user/8", "bingestats/cmd/stop_user/x"):
        c.deliver(topic)
    bridge.look()
    assert stopped == [7]


def test_a_press_the_broker_kept_does_nothing(conn, bridge, join, stopped):
    """It stopped their streams again at every reconnect."""
    add_kid(conn)
    enable(conn, tracked_users=[7])
    c = join()
    c.deliver("bingestats/cmd/stop_user/7", retain=True)
    bridge.look()
    assert stopped == []


def test_settings_change_reconnects_and_disable_goes_offline(conn, bridge, join):
    enable(conn)
    first = join()
    settings.set(conn, "mqtt.password", "changed")
    bridge.look()
    assert len(FakeMqtt.instances) == 2 and first.last("bingestats/status") == "offline" and not first.running
    FakeMqtt.instances[1].connect_ok()
    settings.set(conn, "mqtt.enabled", False)
    bridge.look()
    assert FakeMqtt.instances[1].last("bingestats/status") == "offline"
    assert settings.get(conn, "mqtt.status") == "Switched off"


def test_reconnect_republishes_everything(conn, bridge, join):
    enable(conn)
    c = join()
    n = len(c.published)
    c.on_disconnect(c, None, {}, "network", None)
    bridge.look()
    assert settings.get(conn, "mqtt.status").startswith("Lost the connection")
    c.connect_ok()
    bridge.look()
    assert sum(1 for t in c.topics()[n:] if t.endswith("/config")) == 11


def test_refused_connection_shows_reason(conn, bridge):
    enable(conn)
    bridge.look()
    c = FakeMqtt.instances[0]
    c.on_connect(c, None, {}, 5, None)
    bridge.look()
    assert settings.get(conn, "mqtt.status") == "The broker refused the username or password"
    assert not any(t.endswith("/config") for t in c.topics())


def until(what):
    end = time.time() + 5
    while time.time() < end and not what():
        time.sleep(0.01)
    return what()


def test_a_new_base_topic_starts_again_and_clears_the_old(conn, db_path):
    """Changing it used to leave a second, dead Binge Stats in Home Assistant."""
    enable(conn)
    ha = mqtt.HomeAssistant(db_path, stop_user=None)
    try:
        ha.look(conn)
        assert until(lambda: FakeMqtt.instances)
        first = FakeMqtt.instances[0]
        first.connect_ok()
        assert until(lambda: len(settings.get(conn, "mqtt.published")) == 11)
        ha.look(conn)
        assert len(FakeMqtt.instances) == 1
        settings.set(conn, "mqtt.base_topic", "binge2")
        ha.look(conn)
        assert until(lambda: len(FakeMqtt.instances) == 2) and first.last("bingestats/status") == "offline"
        second = FakeMqtt.instances[1]
        second.connect_ok()
        assert until(lambda: second.last("binge2/state"))
        assert second.last("homeassistant/sensor/bingestats/active_streams/config") == ""
        assert json.loads(second.last("homeassistant/sensor/binge2/active_streams/config"))["state_topic"] == "binge2/state"
    finally:
        ha.close()
    assert second.last("binge2/status") == "offline" and settings.get(conn, "mqtt.status") == "Stopped"


# -- settings ------------------------------------------------------------------------------

class Form(dict):
    def getlist(self, k):
        v = self.get(k, [])
        return v if isinstance(v, list) else [v]


def test_list_settings_round_trip(conn):
    assert settings.get(conn, "mqtt.tracked_users") == []
    settings.get(conn, "mqtt.tracked_users").append(5)                # a caller mutating the default
    assert settings.get(conn, "mqtt.tracked_users") == []
    settings.set(conn, "mqtt.tracked_users", ["3", 1, 3])
    assert settings.get(conn, "mqtt.tracked_users") == [1, 3]


def test_homeassistant_save_validates_and_keeps_password(conn):
    conn.execute("INSERT INTO users (id, username, share_salt) VALUES (7, 'kid', 's')")
    form = Form({"mqtt.enabled": "on", "mqtt.host": " 192.168.4.121 ", "mqtt.port": "1883", "mqtt.username": "bs",
                 "mqtt.password": "secret", "mqtt.base_topic": "bingestats", "mqtt.discovery_prefix": "homeassistant",
                 "tracked_users": ["7"]})
    homeassistant.save(conn, form)
    assert settings.get(conn, "mqtt.host") == "192.168.4.121" and settings.get(conn, "mqtt.password") == "secret"
    assert settings.get(conn, "mqtt.tracked_users") == [7]
    homeassistant.save(conn, Form({**form, "mqtt.password": ""}))
    assert settings.get(conn, "mqtt.password") == "secret"
    v = homeassistant.view(conn)
    assert v["has_password"] and "mqtt.password" not in v and v["users"][0]["tracked"]
    homeassistant.save(conn, Form({**form, "mqtt.password": "", "clear_password": "on"}))
    assert settings.get(conn, "mqtt.password") == ""
    for bad, msg in [({"mqtt.host": ""}, "host"), ({"mqtt.port": "99999"}, "Port"),
                     ({"mqtt.base_topic": "bingestats/#"}, "topic"), ({"mqtt.discovery_prefix": "/ha"}, "topic"),
                     ({"tracked_users": ["42"]}, "Unknown user")]:
        with pytest.raises(ValueError, match=msg):
            homeassistant.save(conn, Form({**form, **bad}))
    assert settings.get(conn, "mqtt.base_topic") == "bingestats"


def test_settings_page_section(logged_in, app_conn):
    app_conn.execute("INSERT INTO users (id, username, friendly_name, share_salt) VALUES (7, 'kid', 'Ollie', 's')")
    body = logged_in.get("/settings").data.decode()
    assert "Home Assistant" in body and "Ollie" in body
    r = logged_in.post("/settings/homeassistant", {"mqtt.enabled": "on", "mqtt.host": "mqtt.local", "mqtt.port": "1883",
                                                   "mqtt.password": "pw", "mqtt.base_topic": "bingestats",
                                                   "mqtt.discovery_prefix": "homeassistant", "tracked_users": "7"})
    assert r.status_code == 302 and r.headers["Location"].endswith("#homeassistant")
    assert settings.get(app_conn, "mqtt.tracked_users") == [7]
    body = logged_in.get("/settings").data.decode()
    assert "pw" not in body.split('id="mqtt_pass"')[1][:300] and "leave blank to keep" in body
