import pytest

from lutron_mqtt.config import ConfigError, parse_config


def _base(**extra):
    return {"repeater": "192.168.1.100", "username": "lutron", "password": "integration", **extra}


def test_parse_minimal_and_defaults():
    cfg = parse_config(_base(devices=[{"id": 165, "kind": "output", "name": "Dolphin"}]))
    assert cfg.repeater == "192.168.1.100"
    assert cfg.mqtt.host == "127.0.0.1" and cfg.mqtt.port == 1883 and cfg.mqtt.prefix == "lutron"
    d = cfg.by_id["165"]
    assert d.kind == "output" and d.name == "Dolphin" and d.id == "165"   # ids are strings


def test_mqtt_overrides():
    cfg = parse_config(_base(mqtt={"host": "h", "port": 8883, "prefix": "lut/", "username": "u", "password": "p"},
                             devices=[]))
    assert (cfg.mqtt.host, cfg.mqtt.port, cfg.mqtt.prefix) == ("h", 8883, "lut")   # trailing slash trimmed
    assert cfg.mqtt.username == "u" and cfg.mqtt.password == "p"


def test_keypad_buttons():
    cfg = parse_config(_base(devices=[{"id": 8, "kind": "keypad", "name": "Entrance",
                                       "buttons": [{"id": 1, "led": 81, "name": "Welcome"}, {"id": 2}]}]))
    kp = cfg.by_id["8"]
    assert [(b.id, b.led, b.name) for b in kp.buttons] == [("1", "81", "Welcome"), ("2", None, "")]


def test_missing_required():
    with pytest.raises(ConfigError):
        parse_config({"username": "u", "password": "p"})


def test_bad_kind_and_duplicates_and_empty_keypad():
    with pytest.raises(ConfigError):
        parse_config(_base(devices=[{"id": 1, "kind": "widget"}]))
    with pytest.raises(ConfigError):
        parse_config(_base(devices=[{"id": 1, "kind": "output"}, {"id": 1, "kind": "sysvar"}]))
    with pytest.raises(ConfigError):
        parse_config(_base(devices=[{"id": 8, "kind": "keypad"}]))   # keypad with no buttons
