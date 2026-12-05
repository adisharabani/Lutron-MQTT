# lutron-mqtt

A small, standalone service that bridges a **Lutron RadioRA2** main repeater to **MQTT**. It connects
to the repeater's telnet integration access point (port 23), publishes each device's state as a
retained MQTT message, accepts writes on a `/set` topic, and keeps an `online`/`offline` status so a
stale retained value isn't trusted when the repeater or the service is down.

It is **agnostic to whatever consumes the topics** — it just needs a repeater and a broker — and it
is happy to run alongside other integrations that also talk to the repeater (it opens one more telnet
session).

## Topics

Under the configured prefix (default `lutron`). Lutron numbers outputs, keypads and system variables
in **separate** id spaces (the same id can be an output *and* a variable), so each lives under its
own namespace — `output`, `var`, `keypad`:

| Topic | Meaning | Retained |
|---|---|---|
| `lutron/output/<id>` | output level `0`–`100` (lights, shades, outlets, fans) | yes |
| `lutron/output/<id>/set` | write it | — |
| `lutron/output/<id>/tilt` | a shade's tilt `0`–`100` | yes |
| `lutron/output/<id>/tilt/set` | write it | — |
| `lutron/var/<id>` | a Lutron integration variable's value | yes |
| `lutron/var/<id>/set` | write it | — |
| `lutron/keypad/<id>/button/<btn>` | `press` / `release` as it happens | no (events) |
| `lutron/keypad/<id>/button/<btn>/set` | payload `press` taps the button | — |
| `lutron/keypad/<id>/button/<btn>/led` | a keypad button's LED, `1` / `0` | yes |
| `lutron/$status` | `online` / `offline` (also the MQTT last-will) | yes |
| `lutron/$structure` | JSON catalog of the followed devices (names, rooms, buttons) | yes |

On connect the service enables all repeater monitoring (`#MONITORING,255,1`) so every change —
including system variables — is pushed, not just replies to its own queries.

## Configure

Copy `config.example.yaml` and fill in your repeater and broker. `kind` is one of `output` (lights,
switches, outlets, fans), `shade` (a level plus tilt), `sysvar` (a Lutron integration variable), or
`keypad` (buttons). Device ids must be unique.

### Auto-discovery

You don't have to list the devices. The main repeater serves its full integration report over plain
HTTP at `http://<repeater>/DbXmlInfo.xml`, so unless the config lists outputs, shades or keypads itself,
the service discovers every output, shade and keypad (with its buttons and LEDs) at startup; any
devices you do list (e.g. sysvars) are added on top, replacing a discovered one with the same id.
To preview what it finds — or to seed a hand-edited list — run:

```bash
python -m lutron_mqtt.discover <repeater>
```

Outputs become `output`, motor outputs become `shade`, and keypads come through with their buttons.
Lutron integration variables (sysvars) aren't in the report, so list any you need by hand even when
the rest is auto-discovered. Discovery lists *everything*; whatever consumes the topics is free to
follow only the ids it cares about.

## Run

```bash
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
./venv/bin/python -m lutron_mqtt -c config.yaml        # -v for debug logging
```

Or install it (`pip install .`) and use the `lutron-mqtt` console script.

To run it as a service, `infra/install.sh` sets up a `lutron-mqtt` system user, a venv in
`/opt/lutron-mqtt`, `/etc/lutron-mqtt.yaml` (from the example the first time — fill it in), and the
systemd unit (`systemd/lutron-mqtt.service`), then enables and starts it. It is safe to re-run.

## Develop / test

```bash
pip install -r requirements.txt pytest
pytest -q
```

The protocol parsing, the command building, the MQTT topic mapping and the connection's byte handling
are all unit-tested without a real repeater or broker.

## Scope

Covers outputs, shades, keypad/Pico buttons and Lutron variables — the things automations need. It
publishes a device *catalog* on `lutron/$structure` (each device's namespace, id, kind, name, room
and, for keypads, buttons), so a consumer can map ids to names without the config file.
