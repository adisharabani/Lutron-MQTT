"""Bridges the repeater (LutronClient) and MQTT, following the device list in the config.

Topic layout under the configured prefix (default `lutron`), modelled on our HomeKit-over-MQTT
service — retained current values, a `/set` topic to write, a retained `$status` with a last-will,
and a retained `$structure` catalog. Each device lives under its Lutron object-type namespace
(output / var / keypad) because outputs, variables and keypads are numbered in separate id spaces:

    lutron/output/<id>                      output level 0..100 (lights, shades, outlets)  (retained)
    lutron/output/<id>/set                  write it
    lutron/output/<id>/tilt                 a shade's tilt 0..100                           (retained)
    lutron/output/<id>/tilt/set             write it
    lutron/var/<id>                         a Lutron integration variable's value          (retained)
    lutron/var/<id>/set                     write it
    lutron/keypad/<id>/button/<btn>         "press" / "release" as it happens          (not retained)
    lutron/keypad/<id>/button/<btn>/set     payload "press" taps the button
    lutron/keypad/<id>/button/<btn>/led     a keypad button's LED, "1" / "0"               (retained)
    lutron/$status                          "online" / "offline"                 (retained, last-will)
    lutron/$structure                       JSON catalog of the followed devices           (retained)

`online`/`offline` tracks the repeater link (and the last-will covers the service dying), so a stale
retained value isn't trusted when either is down. `$structure` carries each device's namespace, id,
kind, name, room and (for keypads) buttons, so a consumer has the catalog without the config file.

The mapping (event_topic, set_commands, initial_queries, structure) is pure so it can be tested on
its own; run() wires it to the broker and the repeater.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

import aiomqtt

from . import protocol
from .config import NAMESPACE, Config
from .lutron import LutronClient

# a repeater event's type → the topic namespace it belongs in
EVENT_NS = {"output": "output", "tilt": "output", "sysvar": "var", "button": "keypad", "led": "keypad"}

log = logging.getLogger("bridge")

# Integration variables are kept across a repeater restart. A restart (e.g. after a programming
# transfer) puts every variable back to its default (0) without telling anyone – the repeater drops
# all integration connections first. So the bridge remembers each variable's last value, and when it
# logs in again after losing the link for at most RESTORE_GAP seconds, a variable that now reads
# differently is written back (and the reset value isn't published, so nothing downstream flips).
# A longer outage, or the bridge's own (re)start, just takes what the repeater says.
RESTORE_GAP = 15 * 60   # seconds offline within which variables are restored
RESTORE_WINDOW = 60     # seconds after logging in during which the query answers are checked


class Bridge:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.prefix = cfg.mqtt.prefix
        self.by_key = cfg.by_key
        self.status_topic = f"{self.prefix}/{protocol.STATUS}"
        self.structure_topic = f"{self.prefix}/{protocol.STRUCTURE}"
        self._pub_q: asyncio.Queue = asyncio.Queue()
        self.clock = time.monotonic
        self._vars: dict[str, str] = {}         # sysvar id → last value the repeater reported
        self._down_at: float | None = None      # when the repeater link went down
        self._restore: dict[str, str] = {}      # sysvar id → value to restore if it reads otherwise
        self._restore_until = 0.0
        self.lutron = LutronClient(cfg.repeater, cfg.username, cfg.password,
                                   on_event=self._on_event, on_ready=self._on_ready, on_status=self._on_status)

    # ------------------------------------------------------------------ pure mapping
    def event_topic(self, ev: dict) -> tuple[str, str, bool] | None:
        """A repeater event → (topic, payload, retain), or None to drop it (an id we don't follow, or
        a kind that doesn't match how it's configured)."""
        t = ev["type"]
        ns = EVENT_NS.get(t)
        if ns is None:
            return None
        dev = self.by_key.get((ns, ev.get("id", "")))
        if not dev:
            return None
        p = self.prefix
        if t == "output":                       # a level on an OUTPUT (output or shade)
            return f"{p}/output/{dev.id}", protocol.format_level(ev["level"]), True
        if t == "tilt" and dev.kind == "shade":
            return f"{p}/output/{dev.id}/tilt", protocol.format_level(ev["level"]), True
        if t == "sysvar":
            return f"{p}/var/{dev.id}", str(ev["value"]), True
        if t == "button":
            return f"{p}/keypad/{dev.id}/button/{ev['button']}", ev["action"], False
        if t == "led":
            # the repeater names an LED by its own component number (e.g. 81), not its button's (1)
            btn = next((b.id for b in dev.buttons if b.led == ev["button"]), None)
            if btn is None:
                return None                     # an LED no listed button has
            return f"{p}/keypad/{dev.id}/button/{btn}/led", "1" if ev["on"] else "0", True
        return None

    def set_commands(self, topic: str, payload: str) -> list[str]:
        """A `.../set` message → the repeater command(s) to run (empty if it isn't ours).

        Topics are `<prefix>/<namespace>/<id>[/...]/set`."""
        head = self.prefix + "/"
        if not topic.startswith(head) or not topic.endswith("/set"):
            return []
        parts = topic[len(head):-len("/set")].split("/")
        if len(parts) < 2:
            return []
        ns, dev_id, rest = parts[0], parts[1], parts[2:]
        dev = self.by_key.get((ns, dev_id))
        if not dev:
            return []
        if ns == "output":
            if not rest:
                return [protocol.cmd_set_output(dev.id, payload.strip())]
            if rest == ["tilt"] and dev.kind == "shade":
                return [protocol.cmd_set_tilt(dev.id, payload.strip())]
        elif ns == "var" and not rest:
            return [protocol.cmd_set_sysvar(dev.id, payload.strip())]
        elif ns == "keypad" and len(rest) == 2 and rest[0] == "button":
            if payload.strip().lower() in ("press", "1", "tap", "on"):
                return protocol.cmd_press(dev.id, rest[1])
        return []

    def initial_queries(self) -> list[str]:
        """Ask the repeater for every followed device's current state, so retained values are fresh."""
        out: list[str] = []
        for d in self.cfg.devices:
            if d.kind in ("output", "shade"):
                out.append(protocol.cmd_query_output(d.id))
                if d.kind == "shade":
                    out.append(protocol.cmd_query_tilt(d.id))
            elif d.kind == "sysvar":
                out.append(protocol.cmd_query_sysvar(d.id))
            elif d.kind == "keypad":
                out += [protocol.cmd_query_led(d.id, b.led) for b in d.buttons if b.led]
        return out

    def structure(self) -> str:
        """The retained `$structure` catalog of the followed devices, as JSON."""
        devs = []
        for d in self.cfg.devices:
            entry = {"ns": d.namespace, "id": d.id, "kind": d.kind}
            if d.name:
                entry["name"] = d.name
            if d.area:
                entry["area"] = d.area
            if d.kind == "keypad":
                entry["buttons"] = [
                    {"id": b.id, **({"name": b.name} if b.name else {}), **({"led": b.led} if b.led else {})}
                    for b in d.buttons]
            devs.append(entry)
        return json.dumps({"devices": devs}, ensure_ascii=False)

    # ------------------------------------------------------------------ repeater callbacks (sync)
    def _on_event(self, ev: dict) -> None:
        if ev["type"] == "sysvar" and ("var", ev.get("id", "")) in self.by_key:
            if self._check_restore(ev["id"], str(ev["value"])):
                return
            self._vars[ev["id"]] = str(ev["value"])
        out = self.event_topic(ev)
        if out:
            self._pub_q.put_nowait(out)

    def _check_restore(self, var_id: str, value: str) -> bool:
        """True if this variable's value is a reset to undo (it has been written back)."""
        want = self._restore.pop(var_id, None)
        if want is None or self.clock() > self._restore_until or value == want:
            return False
        log.warning("variable %s reads %s after the repeater came back (was %s): restoring it",
                    var_id, value, want)
        self.lutron.send(protocol.cmd_set_sysvar(var_id, want))
        return True

    def _on_ready(self) -> None:
        # after a short outage, check the variables' answers below against what they were
        now = self.clock()
        if self._down_at is not None and now - self._down_at <= RESTORE_GAP and self._vars:
            self._restore = dict(self._vars)
            self._restore_until = now + RESTORE_WINDOW
        else:
            self._restore = {}
        self._down_at = None
        # enable every monitoring type first, so the repeater pushes all changes (incl. variables),
        # then read current state so the retained values are fresh right away.
        self.lutron.send_many([protocol.cmd_monitoring()] + self.initial_queries())

    def _on_status(self, up: bool) -> None:
        if not up and self._down_at is None:
            self._down_at = self.clock()
        self._pub_q.put_nowait((self.status_topic, "online" if up else "offline", True))

    # ------------------------------------------------------------------ run
    async def run(self) -> None:
        delay = 1
        loop = asyncio.get_running_loop()
        while True:
            began = loop.time()
            try:
                await self._session()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                # a session always ends with an error (the broker went away), so the wait starts over when
                # it had been up for a while: back within a second or two of a broker restart, not 30 s later
                if loop.time() - began > 60:
                    delay = 1
                log.warning("broker connection: %s; retrying in %ss", e, delay)
            else:
                delay = 1
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    async def _session(self) -> None:
        m = self.cfg.mqtt
        will = aiomqtt.Will(self.status_topic, "offline", qos=1, retain=True)
        async with aiomqtt.Client(m.host, m.port, username=m.username, password=m.password,
                                  identifier=m.client_id, will=will) as client:
            log.info("connected to broker %s:%d (prefix %s)", m.host, m.port, self.prefix)
            await client.publish(self.status_topic, "offline", qos=1, retain=True)
            await client.publish(self.structure_topic, self.structure(), qos=1, retain=True)
            for pattern in (f"{self.prefix}/output/+/set", f"{self.prefix}/output/+/tilt/set",
                            f"{self.prefix}/var/+/set", f"{self.prefix}/keypad/+/button/+/set"):
                await client.subscribe(pattern, qos=1)
            while not self._pub_q.empty():      # nothing from before this connection: the repeater
                self._pub_q.get_nowait()        # is logged in to and read anew below
            pub = asyncio.create_task(self._publisher(client))
            lut = asyncio.create_task(self.lutron.run())
            try:
                async for msg in client.messages:
                    payload = msg.payload.decode(errors="replace") if isinstance(msg.payload, (bytes, bytearray)) else str(msg.payload or "")
                    for command in self.set_commands(str(msg.topic), payload):
                        self.lutron.send(command)
            finally:
                # the repeater session ends with the broker's, completely, before the next one starts
                await self.lutron.stop()
                for t in (pub, lut):
                    t.cancel()
                await asyncio.gather(pub, lut, return_exceptions=True)

    async def _publisher(self, client: aiomqtt.Client) -> None:
        while True:
            topic, payload, retain = await self._pub_q.get()
            try:
                await client.publish(topic, payload, qos=1, retain=retain)
            except Exception:
                log.exception("couldn't publish %s", topic)
