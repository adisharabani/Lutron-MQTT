import json

from lutron_mqtt.bridge import Bridge
from lutron_mqtt.config import parse_config


def _bridge(prefix="lutron"):
    cfg = parse_config({
        "repeater": "r", "username": "u", "password": "p",
        "mqtt": {"prefix": prefix},
        "devices": [
            {"id": 165, "kind": "output", "name": "Dolphin", "area": "Pool"},
            {"id": 12, "kind": "shade", "name": "Shade"},
            {"id": 23, "kind": "sysvar", "name": "Vacation"},
            {"id": 8, "kind": "keypad", "name": "Keypad", "buttons": [{"id": 1, "led": 81}, {"id": 2}]},
        ],
    })
    return Bridge(cfg)


def test_event_topic_mapping():
    b = _bridge()
    assert b.event_topic({"type": "output", "id": "165", "level": 100.0}) == ("lutron/output/165", "100", True)
    assert b.event_topic({"type": "tilt", "id": "12", "level": 45.0}) == ("lutron/output/12/tilt", "45", True)
    assert b.event_topic({"type": "sysvar", "id": "23", "value": "2"}) == ("lutron/var/23", "2", True)
    assert b.event_topic({"type": "button", "id": "8", "button": "1", "action": "press"}) == \
        ("lutron/keypad/8/button/1", "press", False)
    # an LED is reported by its component number (81): published under its button (1)
    assert b.event_topic({"type": "led", "id": "8", "button": "81", "on": True}) == \
        ("lutron/keypad/8/button/1/led", "1", True)
    assert b.event_topic({"type": "led", "id": "8", "button": "82", "on": True}) is None   # no button has it


def test_event_topic_filters_unknown_and_mismatched():
    b = _bridge()
    assert b.event_topic({"type": "output", "id": "999", "level": 1}) is None       # not configured
    assert b.event_topic({"type": "tilt", "id": "165", "level": 5}) is None          # 165 isn't a shade
    assert b.event_topic({"type": "output", "id": "23", "level": 5}) is None         # 23 lives in var, not output


def test_namespaces_keep_same_id_apart():
    # an output and a sysvar can share the id 50; the namespace routes each correctly
    cfg = parse_config({"repeater": "r", "username": "u", "password": "p", "devices": [
        {"id": 50, "kind": "output", "name": "Light"},
        {"id": 50, "kind": "sysvar", "name": "Flag"},
    ]})
    b = Bridge(cfg)
    assert b.event_topic({"type": "output", "id": "50", "level": 100}) == ("lutron/output/50", "100", True)
    assert b.event_topic({"type": "sysvar", "id": "50", "value": "7"}) == ("lutron/var/50", "7", True)
    assert b.set_commands("lutron/output/50/set", "0") == ["#OUTPUT,50,1,0"]
    assert b.set_commands("lutron/var/50/set", "7") == ["#SYSVAR,50,1,7"]


def test_set_commands():
    b = _bridge()
    assert b.set_commands("lutron/output/165/set", "100") == ["#OUTPUT,165,1,100"]
    assert b.set_commands("lutron/var/23/set", "2") == ["#SYSVAR,23,1,2"]
    assert b.set_commands("lutron/output/12/tilt/set", "30") == ["#OUTPUT,12,9,30"]
    assert b.set_commands("lutron/keypad/8/button/1/set", "press") == ["#DEVICE,8,1,3", "#DEVICE,8,1,4"]
    # button payloads that don't mean "tap" do nothing
    assert b.set_commands("lutron/keypad/8/button/1/set", "release") == []


def test_set_commands_ignores_non_set_and_unknown():
    b = _bridge()
    assert b.set_commands("lutron/output/165", "100") == []            # not a /set topic
    assert b.set_commands("lutron/output/999/set", "1") == []          # unknown device
    assert b.set_commands("lutron/output/165/tilt/set", "1") == []     # 165 isn't a shade
    assert b.set_commands("lutron/var/165/set", "1") == []             # 165 isn't a sysvar
    assert b.set_commands("other/output/165/set", "1") == []           # wrong prefix


def test_set_commands_respects_prefix():
    b = _bridge(prefix="house/lutron")
    assert b.set_commands("house/lutron/output/165/set", "100") == ["#OUTPUT,165,1,100"]


def test_initial_queries():
    b = _bridge()
    assert b.initial_queries() == [
        "?OUTPUT,165,1",
        "?OUTPUT,12,1", "?OUTPUT,12,9",
        "?SYSVAR,23,1",
        "?DEVICE,8,81,9",     # only button 1 has an LED
    ]


def test_structure_catalog():
    b = _bridge()
    cat = json.loads(b.structure())["devices"]
    by_id = {d["id"]: d for d in cat}
    assert by_id["165"] == {"ns": "output", "id": "165", "kind": "output", "name": "Dolphin", "area": "Pool"}
    assert by_id["23"] == {"ns": "var", "id": "23", "kind": "sysvar", "name": "Vacation"}
    kp = by_id["8"]
    assert kp["ns"] == "keypad"
    assert kp["buttons"] == [{"id": "1", "led": "81"}, {"id": "2"}]


# ---------------------------------------------------------------- broker sessions (a fake broker and repeater)
import asyncio

import pytest

from lutron_mqtt import bridge as bridge_module
from test_lutron import fake_repeater, until


class FakeBroker:
    """Stands in for aiomqtt.Client: keeps what's published, and its connection drops when told to."""
    sessions: list = []

    def __init__(self, *a, **kw):
        self.published, self.drop = [], asyncio.Event()
        FakeBroker.sessions.append(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload))

    async def subscribe(self, *a, **kw):
        pass

    @property
    def messages(self):
        async def stream():
            await self.drop.wait()
            raise ConnectionError("broker gone")
            yield
        return stream()


def test_repeater_is_logged_in_to_again_after_a_broker_reconnect(monkeypatch):
    """Restarting the broker used to leave the bridge connected to it but never again to the repeater."""
    monkeypatch.setattr(bridge_module.aiomqtt, "Client", FakeBroker)
    FakeBroker.sessions = []

    async def scenario():
        logins = []
        server, port = await fake_repeater(logins)
        b = _bridge()
        b.lutron.host, b.lutron.port, b.lutron.reconnect = "127.0.0.1", port, 0.01
        for n in (1, 2):
            session = asyncio.create_task(b._session())
            await until(lambda: len(FakeBroker.sessions) == n
                        and ("lutron/$status", "online") in FakeBroker.sessions[-1].published)
            assert len(logins) == n
            FakeBroker.sessions[-1].drop.set()
            with pytest.raises(ConnectionError):
                await session
            assert not b.lutron._logged_in and b.lutron._writer is None      # nothing left of that session
        server.close()
        return FakeBroker.sessions

    first, second = asyncio.run(scenario())
    for s in (first, second):
        assert s.published[0] == ("lutron/$status", "offline")              # until the repeater is logged in to
        assert ("lutron/$status", "online") in s.published


class _FakeLutron:
    def __init__(self):
        self.sent = []

    def send(self, c):
        self.sent.append(c)

    def send_many(self, cs):
        self.sent += list(cs)


def _restore_bridge():
    b = _bridge()
    b.lutron = _FakeLutron()
    b.now = 1000.0
    b.clock = lambda: b.now
    return b


def _published(b):
    out = []
    while not b._pub_q.empty():
        out.append(b._pub_q.get_nowait())
    return [o for o in out if not o[0].endswith("$status")]


def test_variable_restored_after_short_repeater_restart():
    b = _restore_bridge()
    b._on_status(True); b._on_ready()
    b._on_event({"type": "sysvar", "id": "23", "value": "1"})
    assert _published(b) == [("lutron/var/23", "1", True)]
    b._on_status(False)                     # the repeater restarts (e.g. a programming transfer) ...
    b.now += 70
    b.lutron.sent.clear()
    b._on_status(True); b._on_ready()       # ... and comes back with the variable at its default
    b._on_event({"type": "sysvar", "id": "23", "value": "0"})
    assert "#SYSVAR,23,1,1" in b.lutron.sent
    assert _published(b) == []              # the reset value is never published
    b._on_event({"type": "sysvar", "id": "23", "value": "1"})   # the repeater confirms the restore
    assert _published(b) == [("lutron/var/23", "1", True)]
    b._on_event({"type": "sysvar", "id": "23", "value": "0"})   # a later real change goes through
    assert _published(b) == [("lutron/var/23", "0", True)]


def test_unchanged_variable_not_rewritten():
    b = _restore_bridge()
    b._on_ready()
    b._on_event({"type": "sysvar", "id": "23", "value": "1"})
    b._on_status(False); b.now += 5; b.lutron.sent.clear(); b._on_ready()
    b._on_event({"type": "sysvar", "id": "23", "value": "1"})
    assert not any(c.startswith("#SYSVAR") for c in b.lutron.sent)


def test_no_restore_after_long_outage_or_fresh_start():
    b = _restore_bridge()
    b._on_ready()                           # fresh start: nothing known, take what it says
    b._on_event({"type": "sysvar", "id": "23", "value": "1"})
    b._on_status(False); b.now += 3600; b.lutron.sent.clear(); b._on_ready()
    b._on_event({"type": "sysvar", "id": "23", "value": "0"})
    assert not any(c.startswith("#SYSVAR") for c in b.lutron.sent)
    assert ("lutron/var/23", "0", True) in _published(b)


def test_restore_window_closes():
    b = _restore_bridge()
    b._on_ready()
    b._on_event({"type": "sysvar", "id": "23", "value": "1"})
    b._on_status(False); b.now += 10; b._on_ready(); b.lutron.sent.clear()
    b.now += 120                            # no answer within the window: later values are real
    b._on_event({"type": "sysvar", "id": "23", "value": "0"})
    assert not any(c.startswith("#SYSVAR") for c in b.lutron.sent)
