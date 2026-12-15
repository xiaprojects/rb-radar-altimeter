"""What goes on the wire, and when.

Every POST that changes a value makes RB-01 log the change to the flight log and
send the WHOLE float map, every addon's keys, to every /bridge/float/ws client.
So the policy here (docs/data-optimisation.md, docs/RALT-IF-v1.0.md "Publish
policy"):

* only keys that changed are posted (a delta), all in one POST;
* state keys go out at once;
* raltft and raltvs go out with a deadband and a period that depend on the
  height: 50 ft / 2 s above publish.high_ft (or with no valid height),
  10 ft / 0.5 s down to publish.low_ft, 1 ft / 0.2 s below it;
* when a POST goes out anyway, every changed meter rides along for free;
* every `keepalive_s` the whole payload is posted with raltalive+1, which
  rebuilds RB-01's map after a restart and tells the plate the addon lives.

`Policy` is pure and clock-injected. `Sender` gets payloads to RB-01: a single
slot that merges, never a queue, so nothing stale piles up behind a slow link.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from .protocol import KEY_ALIVE, KEY_FT, KEY_VALID, KEY_VS, METER_KEYS, SEQ_MAX, STATE_KEYS, STATUS_KEYS

__all__ = ["Policy", "Sender", "KEEPALIVE", "STATE", "METER", "RESPONSE"]

log = logging.getLogger("rbradaraltimeter.publisher")

# Why a payload was produced, for the statistics in the log.
KEEPALIVE, STATE, METER, RESPONSE = "keepalive", "state", "meter", "response"


class Policy:
    def __init__(self, cfg_publish: dict):
        self.cfg = cfg_publish
        self.sent: dict[str, float] = {}   # what RB-01 holds, as far as we know
        self.full_at = 0.0
        self.meter_at = 0.0
        self.alive = 0
        self.need_full = True

    def force_full(self) -> None:
        """The next decide() posts everything: after a reconnect or a failed POST."""
        self.need_full = True

    def band(self, status: dict) -> int:
        """0 cruise (above high_ft or no valid height), 1 between, 2 low."""
        if not status.get(KEY_VALID):
            return 0
        h = status[KEY_FT]
        if h > self.cfg["high_ft"]:
            return 0
        return 1 if h >= self.cfg["low_ft"] else 2

    def decide(self, status: dict, now: float) -> tuple[dict | None, str | None]:
        if self.need_full or now - self.full_at >= self.cfg["keepalive_s"]:
            return self._full(status, now), KEEPALIVE
        delta, reason = {}, None
        for k in STATE_KEYS:
            if status[k] != self.sent.get(k):
                delta[k], reason = status[k], STATE
        b = self.band(status)
        if now - self.meter_at >= self.cfg["period_s"][b]:
            deadband = {KEY_FT: self.cfg["deadband_ft"][b], KEY_VS: self.cfg["vs_deadband_fpm"]}
            for k in METER_KEYS:
                if abs(status[k] - self.sent.get(k, 0)) >= max(deadband[k], 1e-9):
                    delta[k] = status[k]
                    reason = reason or METER
        if not delta:
            return None, None
        self._piggyback(status, delta, now)
        return delta, reason

    def with_response(self, status: dict, resp: dict, now: float) -> dict:
        """The response plus every status key that changed: the POST goes out
        anyway, so the changes cost nothing more."""
        out = dict(resp)
        self._piggyback(status, out, now)
        return out

    def _piggyback(self, status: dict, out: dict, now: float) -> None:
        for k in STATUS_KEYS:
            if status[k] != self.sent.get(k):
                out[k] = status[k]
        if any(k in out for k in METER_KEYS):
            self.meter_at = now
        self.sent.update(out)

    def _full(self, status: dict, now: float) -> dict:
        self.alive = self.alive % SEQ_MAX + 1
        out = {**status, KEY_ALIVE: self.alive}
        self.sent = dict(out)
        self.full_at = self.meter_at = now
        self.need_full = False
        return out


class Sender:
    """Posts payloads from a single slot. put() merges (newer values win) and
    never blocks; run() drains it."""

    def __init__(self, post: Callable[[dict], Awaitable[None]],
                 failed: Callable[[], None] | None = None):
        self.post = post
        self.failed = failed
        self._slot: dict | None = None
        self._wake = asyncio.Event()

    def put(self, payload: dict) -> None:
        self._slot = {**(self._slot or {}), **payload}
        self._wake.set()

    async def run(self) -> None:
        backoff = 0.0
        while True:
            await self._wake.wait()
            self._wake.clear()
            while self._slot is not None:
                payload, self._slot = self._slot, None
                try:
                    await self.post(payload)
                    backoff = 0.0
                except asyncio.CancelledError:
                    raise
                except Exception as e:                       # noqa: BLE001
                    if backoff == 0.0:
                        log.warning("bridge POST failed: %s", e)
                    self._slot = {**payload, **(self._slot or {})}  # under anything newer
                    if self.failed:
                        self.failed()
                    backoff = min(max(backoff * 2.0, 0.5), 30.0)
                    await asyncio.sleep(backoff)
