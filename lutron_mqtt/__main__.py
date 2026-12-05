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
    logging.getLogger("lutron-mqtt").info("following %d device(s); repeater %s, broker %s:%d",
                                          len(cfg.devices), cfg.repeater, cfg.mqtt.host, cfg.mqtt.port)
    try:
        asyncio.run(Bridge(cfg).run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
