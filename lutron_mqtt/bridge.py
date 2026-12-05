"""Bridges the repeater (LutronClient) and MQTT, following the device list in the config.

Topic layout under the configured prefix (default `lutron`), modelled on our HomeKit-over-MQTT
service — retained current values, a `/set` topic to write, a retained `$status` with a last-will:

    lutron/<id>                      output level 0..100, or a sysvar's value   (retained)
    lutron/<id>/set                  write it
    lutron/<id>/tilt                 a shade's tilt 0..100                       (retained)
    lutron/<id>/tilt/set             write it
    lutron/<id>/button/<btn>         "press" / "release" as it happens          (not retained: events)
    lutron/<id>/button/<btn>/set     payload "press" taps the button
    lutron/<id>/button/<btn>/led     a keypad button's LED, "1" / "0"           (retained)
    lutron/$status                   "online" / "offline"                       (retained, last-will)

`online`/`offline` tracks the repeater link (and the last-will covers the service dying), so a stale
retained value isn't trusted when either is down.

The mapping (event_topic, set_commands, initial_queries) is pure so it can be tested on its own; run()
wires it to the broker and the repeater.
"""

from __future__ import annotations

import asyncio
import logging

import aiomqtt

from . import protocol
from .config import Config
from .lutron import LutronClient

log = logging.getLogger("bridge")


class Bridge:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.prefix = cfg.mqtt.prefix
        self.by_id = cfg.by_id
        self.status_topic = f"{self.prefix}/{protocol.STATUS}"
        self._pub_q: asyncio.Queue = asyncio.Queue()
        self.lutron = LutronClient(cfg.repeater, cfg.username, cfg.password,
                                   on_event=self._on_event, on_ready=self._on_ready, on_status=self._on_status)

    # ------------------------------------------------------------------ pure mapping
    def event_topic(self, ev: dict) -> tuple[str, str, bool] | None:
        """A repeater event → (topic, payload, retain), or None to drop it (an id we don't follow, or
        a kind that doesn't match how it's configured)."""
        dev = self.by_id.get(ev.get("id", ""))
        if not dev:
            return None
        t = ev["type"]
        if t == "output" and dev.kind in ("output", "shade"):
            return f"{self.prefix}/{dev.id}", protocol.format_level(ev["level"]), True
        if t == "tilt" and dev.kind == "shade":
            return f"{self.prefix}/{dev.id}/tilt", protocol.format_level(ev["level"]), True
        if t == "sysvar" and dev.kind == "sysvar":
            return f"{self.prefix}/{dev.id}", str(ev["value"]), True
        if t == "button" and dev.kind == "keypad":
            return f"{self.prefix}/{dev.id}/button/{ev['button']}", ev["action"], False
        if t == "led" and dev.kind == "keypad":
            return f"{self.prefix}/{dev.id}/button/{ev['button']}/led", "1" if ev["on"] else "0", True
        return None

    def set_commands(self, topic: str, payload: str) -> list[str]:
        """A `.../set` message → the repeater command(s) to run (empty if it isn't ours)."""
        head = self.prefix + "/"
        if not topic.startswith(head) or not topic.endswith("/set"):
            return []
        parts = topic[len(head):-len("/set")].split("/")
        dev = self.by_id.get(parts[0]) if parts else None
        if not dev:
            return []
        if len(parts) == 1:
            if dev.kind == "sysvar":
                return [protocol.cmd_set_sysvar(dev.id, payload.strip())]
            if dev.kind in ("output", "shade"):
                return [protocol.cmd_set_output(dev.id, payload.strip())]
        elif len(parts) == 2 and parts[1] == "tilt" and dev.kind == "shade":
            return [protocol.cmd_set_tilt(dev.id, payload.strip())]
        elif len(parts) == 3 and parts[1] == "button" and dev.kind == "keypad":
            if payload.strip().lower() in ("press", "1", "tap", "on"):
                return protocol.cmd_press(dev.id, parts[2])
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

    # ------------------------------------------------------------------ repeater callbacks (sync)
    def _on_event(self, ev: dict) -> None:
        out = self.event_topic(ev)
        if out:
            self._pub_q.put_nowait(out)

    def _on_ready(self) -> None:
        self.lutron.send_many(self.initial_queries())

    def _on_status(self, up: bool) -> None:
        self._pub_q.put_nowait((self.status_topic, "online" if up else "offline", True))

    # ------------------------------------------------------------------ run
    async def run(self) -> None:
        delay = 2
        while True:
            try:
                await self._session()
                delay = 2
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("broker connection: %s; retrying in %ss", e, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    async def _session(self) -> None:
        m = self.cfg.mqtt
        will = aiomqtt.Will(self.status_topic, "offline", qos=1, retain=True)
        async with aiomqtt.Client(m.host, m.port, username=m.username, password=m.password,
                                  identifier=m.client_id, will=will) as client:
            log.info("connected to broker %s:%d (prefix %s)", m.host, m.port, self.prefix)
            await client.publish(self.status_topic, "offline", qos=1, retain=True)
            for pattern in (f"{self.prefix}/+/set", f"{self.prefix}/+/tilt/set", f"{self.prefix}/+/button/+/set"):
                await client.subscribe(pattern, qos=1)
            pub = asyncio.create_task(self._publisher(client))
            lut = asyncio.create_task(self.lutron.run())
            try:
                async for msg in client.messages:
                    payload = msg.payload.decode(errors="replace") if isinstance(msg.payload, (bytes, bytearray)) else str(msg.payload or "")
                    for command in self.set_commands(str(msg.topic), payload):
                        self.lutron.send(command)
            finally:
                pub.cancel()
                lut.cancel()
                await self.lutron.stop()

    async def _publisher(self, client: aiomqtt.Client) -> None:
        while True:
            topic, payload, retain = await self._pub_q.get()
            try:
                await client.publish(topic, payload, qos=1, retain=retain)
            except Exception:
                log.exception("couldn't publish %s", topic)
