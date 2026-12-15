"""rb-radar-altimeter: radar altimeter height and callouts for RB-01.

    python3 -m rbradaraltimeter --config /boot/firmware/rb/rb-radar-altimeter.json
    python3 -m rbradaraltimeter --config ../config/rb-radar-altimeter.json --bridge http://127.0.0.1:8080
    python3 -m rbradaraltimeter --bridge http://127.0.0.1:8080 --source sim --profile approach

--bridge points every RB-01 URL (bridge, alert, settings, situation, status) at
another RB-01, such as tools/mock_bridge.py. --source overrides sensor.source.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys

from . import __version__
from .config import ConfigError, load, set_bridge_base
from .daemon import Daemon
from .protocol import SOURCE_CODES
from .sim import PROFILES


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="rbradaraltimeter", description=__doc__.split("\n")[0])
    ap.add_argument("--config", help="configuration file (defaults apply without one)")
    ap.add_argument("--bridge", help="RB-01 base URL, overrides bridge.ws_url and bridge.rest_url")
    ap.add_argument("--source", choices=sorted(SOURCE_CODES), help="overrides sensor.source")
    ap.add_argument("--profile", choices=sorted(PROFILES), help="the sim profile (with --source sim)")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)

    try:
        cfg = load(args.config)
    except ConfigError as e:
        print(f"ERROR {e}", file=sys.stderr)
        return 2
    if args.bridge:
        set_bridge_base(cfg, args.bridge)
    if args.source:
        cfg["sensor"]["source"] = args.source
    if args.profile:
        cfg["sensor"]["sim"]["profile"] = args.profile
    # journald adds the time
    logging.basicConfig(level=cfg["log"]["level"].upper(), format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("rbradaraltimeter").info("rb-radar-altimeter-py %s, source %s, bridge %s",
                                              __version__, cfg["sensor"]["source"], cfg["bridge"]["rest_url"])

    async def run() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for s in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(s, stop.set)
        await Daemon(cfg).run(stop)

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
