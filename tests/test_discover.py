import yaml

from lutron_mqtt.config import build_devices, parse_config
from lutron_mqtt.discover import _render, parse_report

# A small report mirroring the real DbXmlInfo.xml shape: Project > Areas > Area holding Outputs and
# Devices; a keypad Device has Components, each wrapping a Button or an LED; a button's LED shares its
# ProgrammingModelID. Covers each OutputType branch and a button with and without an LED.
SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<Project>
  <Areas>
    <Area Name="Root" IntegrationID="0">
      <Areas>
        <Area Name="Kitchen" IntegrationID="1">
          <Outputs>
            <Output Name="Ceiling" IntegrationID="101" OutputType="NON_DIM_INC"/>
            <Output Name="Pendant" IntegrationID="102" OutputType="INC"/>
            <Output Name="Thermostat" IntegrationID="103" OutputType="HVAC"/>
          </Outputs>
        </Area>
        <Area Name="Living" IntegrationID="2">
          <Outputs>
            <Output Name="Curtain" IntegrationID="205" OutputType="MOTOR"/>
          </Outputs>
          <Devices>
            <Device Name="Entry keypad" IntegrationID="8" DeviceType="PALLADIOM_KEYPAD">
              <Components>
                <Component ComponentNumber="1" ComponentType="BUTTON">
                  <Button Name="Button 1" Engraving="Welcome" ProgrammingModelID="500"/>
                </Component>
                <Component ComponentNumber="2" ComponentType="BUTTON">
                  <Button Name="Button 2" Engraving="" ProgrammingModelID="501"/>
                </Component>
                <Component ComponentNumber="81" ComponentType="LED">
                  <LED ProgrammingModelID="500"/>
                </Component>
              </Components>
            </Device>
            <Device Name="No-button widget" IntegrationID="9" DeviceType="SOMETHING"/>
          </Devices>
        </Area>
      </Areas>
    </Area>
  </Areas>
</Project>
"""


def test_parse_report_maps_each_kind():
    devs = {d["id"]: d for d in parse_report(SAMPLE)}
    # outputs: level-type stays "output", MOTOR becomes "shade", HVAC is skipped entirely
    assert devs["101"] == {"id": "101", "kind": "output", "name": "Ceiling", "area": "Kitchen"}
    assert devs["102"]["kind"] == "output"
    assert "103" not in devs                     # HVAC skipped
    assert devs["205"] == {"id": "205", "kind": "shade", "name": "Curtain", "area": "Living"}


def test_parse_report_keypad_buttons_and_leds():
    devs = {d["id"]: d for d in parse_report(SAMPLE)}
    kp = devs["8"]
    assert kp["kind"] == "keypad" and kp["area"] == "Living"
    # button 1 has an engraving and a paired LED (component 81, same ProgrammingModelID); button 2 neither
    assert kp["buttons"] == [{"id": "1", "led": "81", "name": "Welcome"}, {"id": "2"}]
    assert "9" not in devs                        # a device with no buttons is not exposed


def test_discovered_devices_validate_and_round_trip():
    raw = parse_report(SAMPLE)
    devices = build_devices(raw)                  # the dicts are accepted by the config validator
    by_id = {d.id: d for d in devices}
    assert by_id["205"].kind == "shade"
    kp = by_id["8"]
    assert [(b.id, b.led, b.name) for b in kp.buttons] == [("1", "81", "Welcome"), ("2", None, "")]


def test_render_produces_parseable_config():
    # the CLI output (incl. a keypad with buttons) must parse straight back into a valid config
    text = _render(parse_report(SAMPLE))
    cfg = parse_config(yaml.safe_load("repeater: r\nusername: u\npassword: p\n" + text))
    kp = cfg.by_key[("keypad", "8")]
    assert kp.area == "Living" and [(b.id, b.led) for b in kp.buttons] == [("1", "81"), ("2", None)]
    assert cfg.by_key[("output", "205")].kind == "shade"


def test_build_devices_dedupes_within_namespace():
    raw = [{"id": 5, "kind": "output", "name": "a"}, {"id": 5, "kind": "output", "name": "b"}]
    devices = build_devices(raw)
    assert len(devices) == 1 and devices[0].name == "a"        # first wins
    # but the same id in a different namespace is kept
    both = build_devices([{"id": 5, "kind": "output"}, {"id": 5, "kind": "sysvar"}])
    assert {d.namespace for d in both} == {"output", "var"}
