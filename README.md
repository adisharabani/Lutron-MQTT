# lutron-mqtt

A small, standalone service that bridges a **Lutron RadioRA2** main repeater to **MQTT**. It connects
to the repeater's telnet integration access point (port 23), publishes each device's state as a
retained MQTT message, accepts writes on a `/set` topic, and keeps an `online`/`offline` status so a
stale retained value isn't trusted when the repeater or the service is down.

It is **agnostic to whatever consumes the topics** — it just needs a repeater and a broker — and it
is happy to run alongside other integrations that also talk to the repeater (it opens one more telnet
session).

## Topics

Under the configured prefix (default `lutron`):

| Topic | Meaning | Retained |
|---|---|---|
| `lutron/<id>` | output level `0`–`100`, or a sysvar's value | yes |
| `lutron/<id>/set` | write it (`0`–`100`, or a sysvar value) | — |
| `lutron/<id>/tilt` | a shade's tilt `0`–`100` | yes |
| `lutron/<id>/tilt/set` | write it | — |
| `lutron/<id>/button/<btn>` | `press` / `release` as it happens | no (events) |
| `lutron/<id>/button/<btn>/set` | payload `press` taps the button | — |
| `lutron/<id>/button/<btn>/led` | a keypad button's LED, `1` / `0` | yes |
| `lutron/$status` | `online` / `offline` (also the MQTT last-will) | yes |

## Configure

Copy `config.example.yaml` and fill in your repeater, broker and device list. `kind` is one of
`output` (lights, switches, outlets, fans), `shade` (a level plus tilt), `sysvar` (a Lutron
integration variable), or `keypad` (buttons). Integration ids come from the RadioRA2 integration
report. Device ids must be unique.

## Run

```bash
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
./venv/bin/python -m lutron_mqtt -c config.yaml        # -v for debug logging
```

Or install it (`pip install .`) and use the `lutron-mqtt` console script. See
`systemd/lutron-mqtt.service` for running it as a service.

## Develop / test

```bash
pip install -r requirements.txt pytest
pytest -q
```

The protocol parsing, the command building, the MQTT topic mapping and the connection's byte handling
are all unit-tested without a real repeater or broker.

## Scope

Covers outputs, shades, keypad/Pico buttons and Lutron variables — the things automations need. It
does not expose a device *structure*: the catalog (names, rooms, which id is what) lives wherever the
config is generated, not here.
