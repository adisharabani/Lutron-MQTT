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
