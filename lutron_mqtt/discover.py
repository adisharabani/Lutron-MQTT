"""Auto-discovery of the device list from the repeater's integration report.

A RadioRA2 main repeater serves its full integration report as XML over plain HTTP at
``http://<repeater>/DbXmlInfo.xml`` (no authentication). That report lists every output, shade,
keypad and button with its integration id, so we can deduce the ``devices`` list instead of writing
it by hand. When the config's ``devices`` list is empty the service discovers them at startup; the
``python -m lutron_mqtt.discover`` CLI prints what it would find so you can review it or seed a file.

What we map (everything else in the report is ignored):

* ``Output`` with ``OutputType`` ``MOTOR``            -> kind ``shade`` (a level plus tilt)
* ``Output`` with any other non-HVAC ``OutputType``   -> kind ``output`` (a 0..100 level)
* ``Output`` with ``OutputType`` ``HVAC``             -> skipped (no climate kind in this service)
* ``Device`` with button components                   -> kind ``keypad`` (buttons, LEDs)

A keypad's buttons come from its ``BUTTON`` components; a button's LED is the ``LED`` component that
shares its ``ProgrammingModelID`` (buttons without an LED get ``led: None``). Lutron integration
variables (sysvars) are *not* in the report, so they can't be discovered and must be listed by hand.

Each discovered device also carries an ``area`` key (the Lutron area/room name). ``parse_config``
ignores it, but it is kept in generated YAML as a human label for whoever selects which ids matter.
"""

from __future__ import annotations

import urllib.request
import xml.etree.ElementTree as ET

REPORT_PATH = "/DbXmlInfo.xml"

# OutputType -> our kind. MOTOR is a shade; HVAC has no kind here (skip); everything else is a level.
_SHADE_TYPES = {"MOTOR"}
_SKIP_TYPES = {"HVAC"}


def _tag(e: ET.Element) -> str:
    return e.tag.split("}")[-1]


def fetch_report(repeater: str, timeout: float = 30.0) -> str:
    """Fetch the integration report XML from the repeater over HTTP."""
    url = f"http://{repeater}{REPORT_PATH}"
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 (user's own LAN device)
        return resp.read().decode("utf-8", "replace")


def _area_names(root: ET.Element) -> dict[int, str]:
    """Map each element (by id()) to the name of its nearest enclosing Area."""
    names: dict[int, str] = {}

    def walk(e: ET.Element, area: str | None) -> None:
        if _tag(e) == "Area":
            area = e.attrib.get("Name") or area
        names[id(e)] = area or ""
        for c in e:
            walk(c, area)

    walk(root, None)
    return names


def _keypad(dev: ET.Element) -> list[dict]:
    """Buttons of a keypad Device: [{id, led, name}], LEDs paired by ProgrammingModelID."""
    led_by_model: dict[str, str] = {}
    buttons: list[tuple[str, str, str]] = []  # (component_number, programming_model_id, engraving)
    for comp in dev.iter():
        if _tag(comp) != "Component":
            continue
        num = comp.attrib.get("ComponentNumber", "")
        child = next(iter(comp), None)
        if child is None:
            continue
        model = child.attrib.get("ProgrammingModelID", "")
        if _tag(child) == "LED":
            if num and model:
                led_by_model[model] = num
        elif _tag(child) == "Button":
            # only the engraving is a meaningful label; the Name attribute is a generic "Button N"
            name = (child.attrib.get("Engraving") or "").strip()
            if num:
                buttons.append((num, model, name))
    out = []
    for num, model, name in buttons:
        b: dict = {"id": num}
        if model in led_by_model:
            b["led"] = led_by_model[model]
        if name:
            b["name"] = name
        out.append(b)
    return out


def parse_report(xml_text: str) -> list[dict]:
    """Parse the integration report XML into device dicts that ``parse_config`` accepts."""
    root = ET.fromstring(xml_text)
    areas = _area_names(root)
    devices: list[dict] = []

    for o in root.iter():
        if _tag(o) != "Output":
            continue
        otype = (o.attrib.get("OutputType") or "").upper()
        if otype in _SKIP_TYPES:
            continue
        iid = o.attrib.get("IntegrationID")
        if not iid:
            continue
        kind = "shade" if otype in _SHADE_TYPES else "output"
        devices.append({
            "id": iid, "kind": kind,
            "name": (o.attrib.get("Name") or "").strip(),
            "area": areas.get(id(o), ""),
        })

    for d in root.iter():
        if _tag(d) != "Device":
            continue
        iid = d.attrib.get("IntegrationID")
        if not iid:
            continue
        buttons = _keypad(d)
        if not buttons:
            continue  # only expose devices that actually have buttons
        devices.append({
            "id": iid, "kind": "keypad",
            "name": (d.attrib.get("Name") or "").strip(),
            "area": areas.get(id(d), ""),
            "buttons": buttons,
        })

    return devices


def discover(repeater: str, timeout: float = 30.0) -> list[dict]:
    """Fetch the report from the repeater and return discovered device dicts."""
    return parse_report(fetch_report(repeater, timeout))


def _render(devices: list[dict]) -> str:
    """Render discovered devices as the ``devices:`` block of a config, with area comments."""
    import yaml

    def flow(d: dict) -> str:
        return yaml.safe_dump(d, sort_keys=False, allow_unicode=True, default_flow_style=True).strip()

    lines = ["devices:"]
    for d in devices:
        head = {"id": int(d["id"]) if str(d["id"]).isdigit() else d["id"], "kind": d["kind"]}
        if d.get("name"):
            head["name"] = d["name"]
        if d.get("area"):
            head["area"] = d["area"]
        if d.get("buttons"):
            # block style, so the buttons list can hang off the same mapping
            block = yaml.safe_dump(head, default_flow_style=False, sort_keys=False,
                                   allow_unicode=True).strip().split("\n")
            lines.append(f"  - {block[0]}")
            lines += [f"    {bl}" for bl in block[1:]]
            lines.append("    buttons:")
            for b in d["buttons"]:
                lines.append(f"      - {flow(b)}")
        else:
            lines.append(f"  - {flow(head)}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(
        prog="python -m lutron_mqtt.discover",
        description="Print the devices discovered from a RadioRA2 repeater's integration report.")
    ap.add_argument("repeater", help="repeater host/IP (serves /DbXmlInfo.xml over HTTP)")
    ap.add_argument("--timeout", type=float, default=30.0)
    args = ap.parse_args(argv)

    devices = discover(args.repeater, args.timeout)
    kinds = ", ".join(f"{k}={sum(1 for d in devices if d['kind'] == k)}"
                      for k in ("output", "shade", "keypad"))
    print(f"# {len(devices)} devices discovered from {args.repeater} ({kinds})")
    print("# sysvars are not in the report; add any you need by hand")
    print(_render(devices), end="")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
