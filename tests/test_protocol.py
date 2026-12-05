from lutron_mqtt import protocol as p


def test_parse_output_level():
    assert p.parse_line("~OUTPUT,165,1,100.00") == {"type": "output", "id": "165", "level": 100.0}
    assert p.parse_line("~OUTPUT,165,1,0") == {"type": "output", "id": "165", "level": 0.0}
    assert p.parse_line("~OUTPUT,12,9,45") == {"type": "tilt", "id": "12", "level": 45.0}


def test_parse_sysvar():
    assert p.parse_line("~SYSVAR,23,1,2") == {"type": "sysvar", "id": "23", "value": "2"}
    # other sysvar actions are ignored
    assert p.parse_line("~SYSVAR,23,2,2") is None


def test_parse_device_buttons_and_led():
    assert p.parse_line("~DEVICE,8,1,3") == {"type": "button", "id": "8", "button": "1", "action": "press"}
    assert p.parse_line("~DEVICE,8,1,4") == {"type": "button", "id": "8", "button": "1", "action": "release"}
    assert p.parse_line("~DEVICE,8,81,9,1") == {"type": "led", "id": "8", "button": "81", "on": True}
    assert p.parse_line("~DEVICE,8,81,9,0") == {"type": "led", "id": "8", "button": "81", "on": False}
    assert p.parse_line("~DEVICE,8,1,22,5,100") is None   # battery etc. not carried


def test_parse_junk_and_prompts():
    for line in ("", "GNET>", "~OUTPUT,165", "hello", "#OUTPUT,1,1,100", "?OUTPUT,1,1"):
        assert p.parse_line(line) is None


def test_format_level():
    assert p.format_level("100.00") == "100"
    assert p.format_level(0) == "0"
    assert p.format_level(72.5) == "72.5"
    assert p.format_level("50") == "50"


def test_command_builders():
    assert p.cmd_query_output("165") == "?OUTPUT,165,1"
    assert p.cmd_set_output("165", "100") == "#OUTPUT,165,1,100"
    assert p.cmd_set_output("165", 50, fade="2") == "#OUTPUT,165,1,50,2"
    assert p.cmd_query_tilt("12") == "?OUTPUT,12,9"
    assert p.cmd_set_tilt("12", "45") == "#OUTPUT,12,9,45"
    assert p.cmd_query_sysvar("23") == "?SYSVAR,23,1"
    assert p.cmd_set_sysvar("23", "2") == "#SYSVAR,23,1,2"
    assert p.cmd_query_led("8", "81") == "?DEVICE,8,81,9"
    assert p.cmd_press("8", "1") == ["#DEVICE,8,1,3", "#DEVICE,8,1,4"]
    assert p.cmd_monitoring() == "#MONITORING,255,1"          # enable all monitoring
    assert p.cmd_monitoring(10, 2) == "#MONITORING,10,2"      # disable a specific type
