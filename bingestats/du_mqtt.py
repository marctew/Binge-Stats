"""Showing an app in Home Assistant over MQTT, in one place (APP-STANDARD 16).

Carried into each app by the design updater (like du_web.py): don't edit it in an app; change it in design-uniformity.
Needs paho-mqtt, 1.6 (Ubuntu's python3-paho-mqtt) or 2.x. The app says what Home Assistant should see and what a command
does; this keeps the connection, sends what has changed and tidies up.

    from .du_mqtt import Bridge, Broker, Device

    def messages():                                         # everything HA should know, as {topic: words or a dict}
        dev = Device("postroom", "Postroom", version=__version__, url=PUBLIC_URL)
        dev.sensor("review", "To review", icon="mdi:email-alert-outline")
        dev.switch("claude", "Claude", command="postroom/claude/set")
        dev.button("poll", "Check mail now", command="postroom/poll/press")
        return {**dev.discovery(), "postroom/state": {"review": 3, "claude": True}}

    bridge = Bridge("postroom",
                    broker=lambda: Broker(host, port, user, password),      # None while it's switched off
                    messages=messages, command=lambda topic, payload: ...,
                    subscribe=["postroom/claude/set", "postroom/poll/press"])
    bridge.start()
    bridge.wake()           # something changed: look again now
    bridge.status           # "Connected", or why not, in words for Settings

broker, messages, command and on_status are all called from the bridge's own thread, one at a time, so they can share a
database connection opened there. An error in one is logged and costs that pass, not the connection.

Home Assistant knows an entity by its unique_id and topics: change those in a live app and its history, dashboards and
automations come loose.
"""
import json
import logging
import queue
import threading
import time
from dataclasses import dataclass, field

log = logging.getLogger("du_mqtt")

ON, OFF = "ON", "OFF"
OFF_WORDS = "Switched off"


@dataclass(frozen=True)
class Broker:
    host: str
    port: int = 1883
    user: str = ""
    password: str = field(default="", repr=False)           # so it's never in a log
    tls: bool = False


# ---------- what Home Assistant sees ----------
class Device:
    """One device and its entities. State is one JSON message on <id>/state, a key for each entity, unless an entity says
    otherwise. Any of Home Assistant's own settings can be given as extra words; None leaves one out."""

    def __init__(self, id, name, *, model=None, version=None, url=None, via=None, prefix="homeassistant",
                 available=None, state=None, node=None):
        self.id, self.prefix, self.node = id, prefix or "homeassistant", node or id
        self.available, self.state = available or f"{id}/availability", state or f"{id}/state"
        self.info = _set({"identifiers": [id], "name": name, "manufacturer": "marctew", "model": model or name,
                          "sw_version": version, "configuration_url": url, "via_device": via})
        self._configs = {}

    def entity(self, kind, key, name, **settings) -> dict:
        unique = settings.pop("unique_id", f"{self.id}_{key}")
        c = self._configs[f"{self.prefix}/{kind}/{self.node}/{key}/config"] = _set({
            "name": name, "unique_id": unique, "default_entity_id": f"{kind}.{unique}", "device": self.info,
            "availability_topic": self.available, **settings})
        return c

    def _read(self, kind, key, name, template, settings):
        return self.entity(kind, key, name, **{"state_topic": self.state, "value_template": template, **settings})

    def sensor(self, key, name, **settings):
        return self._read("sensor", key, name, f"{{{{ value_json.{key} }}}}", settings)

    def binary_sensor(self, key, name, **settings):
        return self._read("binary_sensor", key, name, _onoff(key), settings)

    def switch(self, key, name, command, **settings):
        return self._read("switch", key, name, _onoff(key), {"command_topic": command, "payload_on": ON, "payload_off": OFF, **settings})

    def select(self, key, name, command, options, **settings):
        return self._read("select", key, name, f"{{{{ value_json.{key} }}}}", {"command_topic": command, "options": list(options), **settings})

    def number(self, key, name, command, **settings):
        return self._read("number", key, name, f"{{{{ value_json.{key} }}}}", {"command_topic": command, **settings})

    def button(self, key, name, command, **settings):
        return self.entity("button", key, name, **{"command_topic": command, "payload_press": "PRESS", **settings})

    def discovery(self) -> dict:
        """{topic: config} for every entity: put it in what `messages` returns."""
        return dict(self._configs)


def _set(d):
    return {k: v for k, v in d.items() if v is not None}


def _onoff(key):
    return f"{{{{ 'ON' if value_json.{key} else 'OFF' }}}}"


# ---------- the connection ----------
class Bridge:
    """Keeps Home Assistant in step with the app over one connection.

    available   the topic saying whether the app is up. The broker sets it to "offline" if the app disappears
    every       seconds between looks at `messages`; wake() looks at once
    known       (load, save) for a list of topics kept in the app's settings, so an entity that went while the app was
                stopped is still cleared from Home Assistant. Without it, only ones that go while it's running are
    on_status   called with the status whenever it changes, for an app whose pages are another process
    """

    def __init__(self, client_id, *, broker, messages, command=None, subscribe=(), available=None, every=60, known=None,
                 on_status=None):
        self.client_id, self.available, self.every = client_id, available or f"{client_id}/availability", every
        self._broker, self._messages, self._command, self._subscribe = broker, messages, command, list(subscribe)
        self._known, self._on_status = known, on_status
        self._client = self._now = None                     # the paho client, and the Broker it was made with
        self._sent, self._fresh = {}, False                 # topic: payload sent on this connection
        self._commands = queue.Queue()
        self._changed, self._halt, self._thread, self._told = threading.Event(), threading.Event(), None, None
        self.connected, self.status = False, OFF_WORDS

    # ---- for the app ----
    def start(self):
        self._thread = threading.Thread(target=self._run, name=f"mqtt-{self.client_id}", daemon=True)
        self._thread.start()
        return self

    def wake(self):
        """Something changed, the broker's settings included: look now rather than at the next pass."""
        self._changed.set()

    def stop(self, wait=5):
        """Say the app is going, then leave. Home Assistant shows it unavailable."""
        self._halt.set()
        self._changed.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(wait)

    def publish(self, topic, payload, retain=False) -> bool:
        """One message outside `messages`: an event, say. False when there's no connection to send it on."""
        client = self._client
        if client is None or not self.connected:
            return False
        client.publish(topic, _words(payload), qos=1, retain=retain)
        return True

    @property
    def error(self) -> "str | None":
        """The status, when it's meant to be connected and can't be."""
        fine = self.connected or self.status in (OFF_WORDS, "Stopped") or self.status.startswith("Connecting")
        return None if fine else self.status

    # ---- the thread ----
    def _run(self):
        while not self._halt.is_set():
            try:
                self.once()
            except Exception:                               # noqa: BLE001  the next pass tries again
                log.exception("Home Assistant: this pass failed")
            self._tell()
            self._changed.wait(self.every)
            self._changed.clear()
        self._leave()
        self.status = "Stopped"
        self._tell()

    def once(self):
        """One look at the broker's settings and the messages. The thread does this; an app's tests can call it instead."""
        want = self._broker()
        want = want if want and want.host else None
        if want != self._now or (want and self._client is None):
            self._leave()
            self._now = want
            if want is None:
                self.status = OFF_WORDS
            else:
                self._join(want)
        if self.connected:
            self._do_commands()
            self._sync()

    def _join(self, b):
        self.status = f"Connecting to {b.host}:{b.port}"
        try:
            client = make_client(self.client_id)
            if b.user:
                client.username_pw_set(b.user, b.password or None)
            if b.tls:
                client.tls_set()
            client.will_set(self.available, "offline", qos=1, retain=True)
            client.reconnect_delay_set(min_delay=2, max_delay=60)
            client.on_connect, client.on_disconnect, client.on_message = self._joined, self._lost, self._heard
            client.on_connect_fail = self._unreachable
            self._client = client                           # before it connects: the callbacks check it's still theirs
            client.connect_async(b.host, int(b.port), keepalive=60)
            client.loop_start()
        except ImportError:
            self._client, self.status = None, "paho-mqtt isn't installed on this machine"
        except Exception as e:                              # noqa: BLE001  a host that can't be one, say
            self._client, self.status = None, f"Couldn't start: {type(e).__name__}"
            log.warning("Home Assistant: %s", self.status)

    def _leave(self):
        client, was = self._client, self.connected
        self._client, self.connected, self._sent, self._fresh = None, False, {}, False
        while not self._commands.empty():
            self._commands.get_nowait()
        if client is None:
            return
        try:
            if was:
                client.publish(self.available, "offline", qos=1, retain=True).wait_for_publish(2)
            client.disconnect()
            client.loop_stop()
        except Exception:                                   # noqa: BLE001  leaving a broken connection
            log.debug("Home Assistant: leaving", exc_info=True)

    def _sync(self):
        if self._fresh:                                     # a new connection: send everything again
            self._fresh, self._sent = False, {}
        wanted = {t: _words(p) for t, p in self._messages().items()}
        known = set(self._known[0]() or []) if self._known else set()
        configs = {t for t in wanted if t.endswith("/config")}
        for topic in sorted((known | {t for t in self._sent if t.endswith("/config")}) - configs):
            self._client.publish(topic, "", qos=1, retain=True)         # an empty config takes the entity out of HA
            self._sent.pop(topic, None)
        for topic in sorted(wanted, key=lambda t: not t.endswith("/config")):           # an entity before its state
            if self._sent.get(topic) != wanted[topic]:
                self._client.publish(topic, wanted[topic], qos=1, retain=True)
                self._sent[topic] = wanted[topic]
        if self._known and known != configs:
            self._known[1](sorted(configs))

    def _do_commands(self):
        while True:
            try:
                topic, payload = self._commands.get_nowait()
            except queue.Empty:
                return
            try:
                self._command(topic, payload)
            except Exception:                               # noqa: BLE001
                log.exception("Home Assistant: a command on %s failed", topic)

    def _tell(self):
        now = self.status                                   # paho's thread can change it while the app is saving this one
        if self._on_status and now != self._told:
            try:
                self._on_status(now)
                self._told = now
            except Exception:                               # noqa: BLE001
                log.exception("Home Assistant: keeping the status")

    # ---- paho's thread. The last arguments differ between 1.x and 2.x ----
    def _joined(self, client, _data, _flags, code, *_):
        if client is not self._client:
            return
        if refused(code):
            self.connected, self.status = False, explain(code)
            log.warning("Home Assistant: %s", self.status)
        else:
            client.publish(self.available, "online", qos=1, retain=True)
            if self._subscribe:
                client.subscribe([(t, 1) for t in self._subscribe])
            self._fresh = self.connected = True
            self.status = "Connected"
        self._changed.set()

    def _unreachable(self, client, *_):
        if client is self._client:
            self.status = f"Couldn't reach {self._now.host}:{self._now.port}; trying again"
            self._changed.set()

    def _lost(self, client, *_):
        if client is not self._client or not self.connected:
            return
        self.connected, self.status = False, "Lost the connection; trying again"
        self._changed.set()

    def _heard(self, client, _data, msg):
        if client is not self._client or self._command is None:
            return
        if msg.retain:              # kept by the broker from some earlier time: it would run again at every reconnect
            log.warning("Home Assistant: ignored an old command kept on %s", msg.topic)
            return
        self._commands.put((msg.topic, msg.payload.decode("utf-8", "replace").strip()))
        self._changed.set()


def _words(payload) -> str:
    return payload if isinstance(payload, str) else json.dumps(payload, default=str)


def make_client(client_id):
    import paho.mqtt.client as mqtt
    if hasattr(mqtt, "CallbackAPIVersion"):
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, clean_session=True)
    return mqtt.Client(client_id=client_id, clean_session=True)


def refused(code) -> bool:
    return code.is_failure if hasattr(code, "is_failure") else code != 0


def explain(code) -> str:
    """A refusal as a sentence. Mosquitto's answer to a wrong login comes through several ways, by version."""
    n, said = getattr(code, "value", code), str(code).lower()
    if n in (4, 5, 134, 135) or any(w in said for w in ("authori", "password", "user name")):
        return "The broker refused the username or password"
    return f"The broker refused the connection ({code})"


def try_broker(b: Broker, client_id="du-test", timeout=8) -> "tuple[bool, str]":
    """For a Test button: connect and leave again. (whether it worked, a sentence)."""
    answered, answer = threading.Event(), []

    def joined(_c, _d, _f, code, *_):
        answer.append(code)
        answered.set()
    try:
        client = make_client(client_id)
        if b.user:
            client.username_pw_set(b.user, b.password or None)
        if b.tls:
            client.tls_set()
        client.on_connect = joined
        client.connect_timeout = timeout                    # 1.6 has no such setting, and ignores it
        client.connect(b.host, int(b.port), keepalive=10)
    except ImportError:
        return False, "paho-mqtt isn't installed on this machine."
    except Exception as e:                                  # noqa: BLE001
        return False, f"Couldn't reach {b.host}:{b.port} ({getattr(e, 'strerror', None) or type(e).__name__})."
    client.loop_start()
    end = time.monotonic() + timeout
    answered.wait(max(0, end - time.monotonic()))
    client.disconnect()
    client.loop_stop()
    if not answer:
        return False, f"{b.host}:{b.port} didn't answer as an MQTT broker."
    return (False, explain(answer[0]) + ".") if refused(answer[0]) else (True, f"Connected to {b.host}:{b.port}.")
