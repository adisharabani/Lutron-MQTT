"""Loading the service's configuration. The file is generated elsewhere (for our house, from the
RadioRA2 integration report, the room list and the HomeKit structure) and handed to this service,
which is otherwise agnostic to how it was produced. Minimal on purpose: enough to know how to reach
the repeater and the broker, and which integration ids to follow and how to treat each.

YAML shape:

    repeater: 192.168.1.100
    username: lutron
    password: integration
    mqtt:
      host: 127.0.0.1
      port: 1883
      prefix: lutron           # topic root (default "lutron")
      username: ...            # optional
      password: ...            # optional
      client_id: lutron-mqtt   # optional
    devices:
      - { id: 165, kind: output, name: Dolphin switch }
      - { id: 12,  kind: shade,  name: Living room shade }
      - { id: 23,  kind: sysvar, name: Vacation mode }
      - { id: 8,   kind: keypad, name: Entrance keypad,
          buttons: [ { id: 1, led: 81, name: Welcome }, { id: 2, led: 82, name: Goodbye } ] }

kinds: output (lights, switches, outlets, fans — a 0..100 level), shade (a level plus tilt),
sysvar (a Lutron integration variable), keypad (physical/Pico buttons: press events in, a press can
be sent out, LED state where a button has one).

Lutron numbers outputs, devices (keypads) and system variables in *separate* id spaces, so the same
integration id can be an output and a variable at once. Each kind therefore lives under its own topic
namespace (output / var / keypad), and devices are keyed on (namespace, id) — so ids only need to be
unique within a namespace. output and shade are both OUTPUT objects and share the "output" namespace.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

KINDS = ("output", "shade", "sysvar", "keypad")
NAMESPACE = {"output": "output", "shade": "output", "sysvar": "var", "keypad": "keypad"}


class ConfigError(ValueError):
    pass


@dataclass
class Button:
    id: str
    led: str | None = None
    name: str = ""


@dataclass
class Device:
    id: str
    kind: str
    name: str = ""
    area: str = ""
    buttons: list[Button] = field(default_factory=list)

    @property
    def namespace(self) -> str:
        return NAMESPACE[self.kind]


@dataclass
class MqttConfig:
    host: str = "127.0.0.1"
    port: int = 1883
    prefix: str = "lutron"
    username: str | None = None
    password: str | None = None
    client_id: str = "lutron-mqtt"


@dataclass
class Config:
    repeater: str
    username: str
    password: str
    mqtt: MqttConfig
    devices: list[Device]

    @property
    def by_key(self) -> dict[tuple[str, str], Device]:
        """Keyed on (namespace, id), since the same id can exist in more than one namespace."""
        return {(d.namespace, d.id): d for d in self.devices}


def _str(v) -> str:
    return str(v).strip()


def _device(raw: dict) -> Device:
    if "id" not in raw:
        raise ConfigError(f"device without an id: {raw}")
    kind = _str(raw.get("kind", "output")).lower()
    if kind not in KINDS:
        raise ConfigError(f"device {raw['id']}: kind must be one of {', '.join(KINDS)} (got {kind!r})")
    buttons = []
    for b in raw.get("buttons") or []:
        if "id" not in b:
            raise ConfigError(f"device {raw['id']}: a button without an id")
        buttons.append(Button(id=_str(b["id"]), led=(_str(b["led"]) if b.get("led") is not None else None),
                              name=_str(b.get("name", ""))))
    if kind == "keypad" and not buttons:
        raise ConfigError(f"device {raw['id']}: a keypad needs at least one button")
    return Device(id=_str(raw["id"]), kind=kind, name=_str(raw.get("name", "")),
                  area=_str(raw.get("area", "")), buttons=buttons)


def build_devices(raw: list[dict]) -> list[Device]:
    """Validate a list of device dicts (e.g. from discovery) into Devices, dropping duplicate ids."""
    devices, seen = [], set()
    for d in raw:
        dev = _device(d)
        key = (dev.namespace, dev.id)
        if key in seen:
            continue
        seen.add(key)
        devices.append(dev)
    return devices


def wants_discovery(listed: list[Device]) -> bool:
    """Discover outputs/shades/keypads unless the config lists any itself (sysvars can't be discovered,
    so listing only sysvars still discovers the rest)."""
    return not any(d.kind in ("output", "shade", "keypad") for d in listed)


def merge_devices(listed: list[Device], discovered: list[Device]) -> list[Device]:
    """Discovered devices plus the listed ones; a listed device replaces a discovered one with the
    same (namespace, id)."""
    mine = {(d.namespace, d.id): d for d in listed}
    out = [mine.pop((d.namespace, d.id), d) for d in discovered]
    return out + list(mine.values())


def parse_config(data: dict) -> Config:
    for key in ("repeater", "username", "password"):
        if not data.get(key):
            raise ConfigError(f"missing required setting: {key}")
    m = data.get("mqtt") or {}
    mqtt = MqttConfig(
        host=_str(m.get("host", "127.0.0.1")), port=int(m.get("port", 1883)),
        prefix=_str(m.get("prefix", "lutron")).rstrip("/") or "lutron",
        username=(_str(m["username"]) if m.get("username") else None),
        password=(str(m["password"]) if m.get("password") else None),
        client_id=_str(m.get("client_id", "lutron-mqtt")))
    devices = [_device(d) for d in (data.get("devices") or [])]
    keys = [(d.namespace, d.id) for d in devices]
    dupes = sorted({f"{ns}/{i}" for ns, i in keys if keys.count((ns, i)) > 1})
    if dupes:
        raise ConfigError(f"device ids must be unique within a namespace; repeated: {', '.join(dupes)}")
    return Config(repeater=_str(data["repeater"]), username=_str(data["username"]),
                  password=str(data["password"]), mqtt=mqtt, devices=devices)


def load_config(path: str | Path) -> Config:
    text = Path(path).read_text()
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ConfigError("the config file must be a YAML mapping")
    return parse_config(data)
