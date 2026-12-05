"""The RadioRA2 integration protocol, as pure functions so they can be tested without a repeater or
a broker: parsing the responses the main repeater sends, building the commands we send it, and the
MQTT topic layout. The socket and MQTT I/O live in lutron.py and bridge.py and call these.

Protocol reference (the telnet integration access point, port 23):
  responses (unsolicited or to a query)
    ~OUTPUT,<id>,1,<level>        an output's level, 0..100 (lights, shades, outlets, fans)
    ~OUTPUT,<id>,9,<level>        a shade's tilt, 0..100
    ~DEVICE,<id>,<button>,3       a button was pressed
    ~DEVICE,<id>,<button>,4       a button was released
    ~DEVICE,<id>,<button>,9,<0|1> a keypad button's LED turned off/on
    ~SYSVAR,<id>,1,<value>        a Lutron integration variable's value
  commands we send
    ?OUTPUT,<id>,1 / #OUTPUT,<id>,1,<level>[,<fade>]      read / set a level
    ?OUTPUT,<id>,9 / #OUTPUT,<id>,9,<level>               read / set tilt
    ?SYSVAR,<id>,1 / #SYSVAR,<id>,1,<value>               read / set a variable
    ?DEVICE,<id>,<led>,9                                  read a button's LED
    #DEVICE,<id>,<button>,3 then ,4                       press and release a button
    #MONITORING,<type>,<action>                           turn a monitoring type on (1) / off (2)

By default the repeater only pushes some kinds of change unsolicited; enabling all monitoring
(`#MONITORING,255,1`) makes it push every change — outputs, buttons, LEDs and system variables — so
we don't miss a variable change just because nobody queried it.
"""

from __future__ import annotations

STATUS = "$status"       # retained <prefix>/$status: "online" / "offline"
STRUCTURE = "$structure" # retained <prefix>/$structure: JSON catalog of followed devices
MONITOR_ALL = 255        # #MONITORING type meaning "all monitoring"


def _num(text: str):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def format_level(level) -> str:
    """A Lutron level ('100.00', 72.5) as a short string: whole numbers without a decimal."""
    n = _num(str(level)) if not isinstance(level, (int, float)) else float(level)
    if n is None:
        return str(level)
    return str(int(n)) if float(n).is_integer() else f"{n:g}"


def parse_line(line: str) -> dict | None:
    """One response line from the repeater → a normalized event, or None if it's not one we carry.

    Events: {"type": "output"|"tilt", "id", "level"(float)}, {"type": "sysvar", "id", "value"},
            {"type": "button", "id", "button", "action": "press"|"release"},
            {"type": "led", "id", "button", "on"(bool)}.
    """
    parts = [p.strip() for p in (line or "").strip().split(",")]
    if len(parts) < 3 or not parts[1]:
        return None
    head, dev = parts[0], parts[1]
    if head == "~OUTPUT":
        action, level = parts[2], (_num(parts[3]) if len(parts) >= 4 else None)
        if action == "1" and level is not None:
            return {"type": "output", "id": dev, "level": level}
        if action == "9" and level is not None:
            return {"type": "tilt", "id": dev, "level": level}
        return None
    if head == "~SYSVAR" and parts[2] == "1" and len(parts) >= 4:
        return {"type": "sysvar", "id": dev, "value": parts[3]}
    if head == "~DEVICE" and len(parts) >= 4:
        button, action = parts[2], parts[3]
        if action == "3":
            return {"type": "button", "id": dev, "button": button, "action": "press"}
        if action == "4":
            return {"type": "button", "id": dev, "button": button, "action": "release"}
        if action == "9" and len(parts) >= 5:
            return {"type": "led", "id": dev, "button": button, "on": parts[4] == "1"}
    return None


# ---- commands we send to the repeater
def cmd_query_output(dev: str) -> str:
    return f"?OUTPUT,{dev},1"


def cmd_query_tilt(dev: str) -> str:
    return f"?OUTPUT,{dev},9"


def cmd_set_output(dev: str, level, fade: str | None = None) -> str:
    cmd = f"#OUTPUT,{dev},1,{format_level(level)}"
    return cmd + (f",{fade}" if fade else "")


def cmd_set_tilt(dev: str, level) -> str:
    return f"#OUTPUT,{dev},9,{format_level(level)}"


def cmd_query_sysvar(dev: str) -> str:
    return f"?SYSVAR,{dev},1"


def cmd_set_sysvar(dev: str, value) -> str:
    return f"#SYSVAR,{dev},1,{value}"


def cmd_query_led(dev: str, led: str) -> str:
    return f"?DEVICE,{dev},{led},9"


def cmd_press(dev: str, button: str) -> list[str]:
    """A momentary press: Lutron wants a press (3) then a release (4)."""
    return [f"#DEVICE,{dev},{button},3", f"#DEVICE,{dev},{button},4"]


def cmd_monitoring(mtype: int | str = MONITOR_ALL, action: int | str = 1) -> str:
    """Enable (action 1) or disable (2) a monitoring type; 255 enables all of them."""
    return f"#MONITORING,{mtype},{action}"
