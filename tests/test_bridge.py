from lutron_mqtt.bridge import Bridge
from lutron_mqtt.config import parse_config


def _bridge(prefix="lutron"):
    cfg = parse_config({
        "repeater": "r", "username": "u", "password": "p",
        "mqtt": {"prefix": prefix},
        "devices": [
            {"id": 165, "kind": "output", "name": "Dolphin"},
            {"id": 12, "kind": "shade", "name": "Shade"},
            {"id": 23, "kind": "sysvar", "name": "Vacation"},
            {"id": 8, "kind": "keypad", "name": "Keypad", "buttons": [{"id": 1, "led": 81}, {"id": 2}]},
        ],
    })
    return Bridge(cfg)


def test_event_topic_mapping():
    b = _bridge()
    assert b.event_topic({"type": "output", "id": "165", "level": 100.0}) == ("lutron/165", "100", True)
    assert b.event_topic({"type": "tilt", "id": "12", "level": 45.0}) == ("lutron/12/tilt", "45", True)
    assert b.event_topic({"type": "sysvar", "id": "23", "value": "2"}) == ("lutron/23", "2", True)
    assert b.event_topic({"type": "button", "id": "8", "button": "1", "action": "press"}) == \
        ("lutron/8/button/1", "press", False)
    assert b.event_topic({"type": "led", "id": "8", "button": "81", "on": True}) == \
        ("lutron/8/button/81/led", "1", True)


def test_event_topic_filters_unknown_and_mismatched():
    b = _bridge()
    assert b.event_topic({"type": "output", "id": "999", "level": 1}) is None       # not configured
    assert b.event_topic({"type": "tilt", "id": "165", "level": 5}) is None          # 165 isn't a shade
    assert b.event_topic({"type": "output", "id": "23", "level": 5}) is None         # 23 is a sysvar


def test_set_commands():
    b = _bridge()
    assert b.set_commands("lutron/165/set", "100") == ["#OUTPUT,165,1,100"]
    assert b.set_commands("lutron/23/set", "2") == ["#SYSVAR,23,1,2"]
    assert b.set_commands("lutron/12/tilt/set", "30") == ["#OUTPUT,12,9,30"]
    assert b.set_commands("lutron/8/button/1/set", "press") == ["#DEVICE,8,1,3", "#DEVICE,8,1,4"]
    # button payloads that don't mean "tap" do nothing
    assert b.set_commands("lutron/8/button/1/set", "release") == []


def test_set_commands_ignores_non_set_and_unknown():
    b = _bridge()
    assert b.set_commands("lutron/165", "100") == []                 # not a /set topic
    assert b.set_commands("lutron/999/set", "1") == []               # unknown device
    assert b.set_commands("lutron/165/tilt/set", "1") == []          # 165 isn't a shade
    assert b.set_commands("other/165/set", "1") == []                # wrong prefix


def test_set_commands_respects_prefix():
    b = _bridge(prefix="house/lutron")
    assert b.set_commands("house/lutron/165/set", "100") == ["#OUTPUT,165,1,100"]


def test_initial_queries():
    b = _bridge()
    assert b.initial_queries() == [
        "?OUTPUT,165,1",
        "?OUTPUT,12,1", "?OUTPUT,12,9",
        "?SYSVAR,23,1",
        "?DEVICE,8,81,9",     # only button 1 has an LED
    ]
