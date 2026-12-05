"""Entry point: `python -m lutron_mqtt -c /path/to/config.yaml` (or the `lutron-mqtt` script)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from .bridge import Bridge
from .config import ConfigError, load_config


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="lutron-mqtt",
                                 description="Bridge a Lutron RadioRA2 main repeater to MQTT.")
    ap.add_argument("-c", "--config", required=True, help="path to the YAML config file")
    ap.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    try:
        cfg = load_config(args.config)
    except (OSError, ConfigError) as e:
        print(f"lutron-mqtt: {e}", file=sys.stderr)
        return 2
    log = logging.getLogger("lutron-mqtt")
    from .config import build_devices, merge_devices, wants_discovery
    if wants_discovery(cfg.devices):
        from .discover import discover
        try:
            found = build_devices(discover(cfg.repeater))
        except (OSError, ConfigError) as e:
            print(f"lutron-mqtt: auto-discovery from {cfg.repeater} failed: {e}", file=sys.stderr)
            return 2
        log.info("auto-discovered %d device(s) from %s; %d listed in the config", len(found),
                 cfg.repeater, len(cfg.devices))
        cfg.devices = merge_devices(cfg.devices, found)
    log.info("following %d device(s); repeater %s, broker %s:%d",
             len(cfg.devices), cfg.repeater, cfg.mqtt.host, cfg.mqtt.port)
    try:
        asyncio.run(Bridge(cfg).run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
