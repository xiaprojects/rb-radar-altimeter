"""The loop that joins the core, the height source, RB-01's services and the
bridge.

Everything runs on one asyncio event loop, so Core and Policy need no lock. The
bridge listener, the sender, the /situation and /status listeners, the
airfield loader and the mapping poller are tasks beside the tick. A radar
device is read through the same loop (add_reader).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter

from .alerts import AlertPusher
from .bridge import Bridge
from .core import Core
from .protocol import (
    KEY_STATUS, SOURCE_GPS_FIELD, SOURCE_GPS_GRID, SOURCE_NAMES, SOURCE_RADAR, SOURCE_SIM,
    STATUS_STOPPED,
)
from .publisher import RESPONSE, Policy, Sender
from .rb01 import fetch_json, listen_json
from .sources import Airfields, GpsFieldSource, GpsGridSource, RadarSource, SimSource

log = logging.getLogger("rbradaraltimeter")

AIRFIELDS_RETRY_S = 10.0


class Daemon:
    def __init__(self, cfg: dict, source=None, clock=time.monotonic):
        self.cfg = cfg
        self.clock = clock
        self.core = Core(cfg)
        self.policy = Policy(cfg["publish"])
        self.bridge = Bridge(cfg["bridge"])
        self.sender = Sender(self.bridge.post, failed=self.policy.force_full)
        self.pusher = AlertPusher(cfg, clock)
        self.airfields: Airfields | None = None
        self.loop = None
        self.source = source if source is not None else self.make_source(self.core.source)
        self.core.set_source(self.source.code, self.source.stale_s)
        self.stats: Counter = Counter()
        self.samples = 0
        self.lost_at: float | None = None
        self.lost_reported = False

    def make_source(self, code: int):
        s = self.cfg["sensor"]
        if code == SOURCE_RADAR:
            return RadarSource(s["radar"], s["stale_s"], clock=self.clock)
        if code == SOURCE_GPS_FIELD:
            return GpsFieldSource(s["gps_field"], self.airfields)
        if code == SOURCE_GPS_GRID:
            return GpsGridSource(s["gps_grid"])
        if code == SOURCE_SIM:
            return SimSource(self.clock(), s["sim"]["profile"])
        raise ValueError(code)

    def switch_source(self, code: int) -> None:
        if code == self.source.code:
            return
        log.info("source %s -> %s", SOURCE_NAMES[self.source.code], SOURCE_NAMES[code])
        self.source.close()
        self.source = self.make_source(code)
        if self.loop is not None:
            self.source.start(self.loop)
        self.core.set_source(code, self.source.stale_s)

    # -- inputs ----------------------------------------------------------------
    def on_frame(self, frame: dict, live: bool) -> None:
        now = self.clock()
        resp = self.core.on_frame(frame, live, now)
        if self.core.requested_source is not None:
            self.switch_source(self.core.requested_source)
            self.core.requested_source = None
        if resp is not None:
            self.sender.put(self.policy.with_response(self.core.status_payload(), resp, now))
            self.stats[RESPONSE] += 1
        self.drain(now)

    def on_situation(self, frame: dict) -> None:
        now = self.clock()
        self.core.on_situation(now, frame)
        self.source.on_situation(now, frame)

    def on_status(self, frame: dict) -> None:
        self.source.on_status(self.clock(), frame)

    def set_airfields(self, rows) -> None:
        self.airfields = Airfields(rows)
        log.info("%d airfields", len(self.airfields))
        if isinstance(self.source, GpsFieldSource):
            self.source.set_airfields(self.airfields)

    def on_link(self, up: bool) -> None:
        if up:
            self.lost_at, self.lost_reported = None, False
            self.policy.force_full()  # RB-01 may have restarted and lost everything
        else:
            self.lost_at = self.clock()

    def on_bridge_lost(self) -> None:
        """Runs once the WebSocket has been down for bridge.ws_grace_s. The
        callouts do not need the bridge (they go to POST /alert), so they go on."""
        log.warning("bridge lost for %.1f s: the plate cannot see or switch the addon",
                    self.cfg["bridge"]["ws_grace_s"])

    # -- the loop ----------------------------------------------------------------
    def drain(self, now: float) -> None:
        calls, self.core.calls = self.core.calls, []
        for c in calls:
            self.pusher.push(c, now)

    def tick(self, now: float) -> None:
        if self.core.enabled:
            for s in self.source.read(now):
                self.core.on_sample(s)
                self.samples += 1
            self.core.tick(now)
        self.drain(now)
        payload, reason = self.policy.decide(self.core.status_payload(), now)
        if payload is not None:
            self.sender.put(payload)
            self.stats[reason] += 1
        if (self.lost_at is not None and not self.lost_reported
                and now - self.lost_at >= self.cfg["bridge"]["ws_grace_s"]):
            self.lost_reported = True
            self.on_bridge_lost()

    def log_stats(self) -> None:
        s, p = self.stats, self.pusher.stats
        log.info("last minute: %d samples, %d posts (keepalive %d, state %d, meter %d, response %d); "
                 "alerts raised %d, failed %d, no row %d, over rate %d, late %d",
                 self.samples, sum(s.values()), s["keepalive"], s["state"], s["meter"], s["response"],
                 p["raised"], p["failed"], p["no_row"], p["dropped_rate"], p["dropped_late"])
        self.stats.clear()
        for k in p:
            p[k] = 0
        self.samples = 0

    async def load_airfields(self) -> None:
        url = self.cfg["rb01"]["airfields_url"]
        while True:
            try:
                self.set_airfields(await fetch_json(url))
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:                       # noqa: BLE001
                log.warning("cannot read %s: %s (gps_field waits for it)", url, e)
            await asyncio.sleep(AIRFIELDS_RETRY_S)

    async def run(self, stop: asyncio.Event) -> None:
        self.loop = asyncio.get_running_loop()
        self.source.start(self.loop)
        r = self.cfg["rb01"]
        tasks = [asyncio.create_task(self.bridge.listen(self.on_frame, self.on_link)),
                 asyncio.create_task(self.sender.run()),
                 asyncio.create_task(self.pusher.poll_mapping()),
                 asyncio.create_task(self.load_airfields()),
                 asyncio.create_task(listen_json(r["situation_ws"], self.on_situation, "situation")),
                 asyncio.create_task(listen_json(r["status_ws"], self.on_status, "status"))]
        period = self.cfg["sensor"]["period_s"]
        next_tick = self.clock()
        stats_at = next_tick + 60
        try:
            while not stop.is_set():
                now = self.clock()
                self.tick(now)
                if now >= stats_at:
                    self.log_stats()
                    stats_at = now + 60
                next_tick += period
                if next_tick < now:          # fell behind (a stall): do not burst to catch up
                    next_tick = now + period
                try:
                    await asyncio.wait_for(stop.wait(), max(0.0, next_tick - self.clock()))
                except TimeoutError:
                    pass
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.source.close()
            try:                              # last words: best effort
                await self.bridge.post({KEY_STATUS: STATUS_STOPPED})
            except Exception as e:            # noqa: BLE001
                log.debug("final POST failed: %s", e)
            await self.pusher.close()
            await self.bridge.close()
            log.info("stopped")
