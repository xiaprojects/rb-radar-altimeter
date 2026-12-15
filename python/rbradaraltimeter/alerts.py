"""The alert pusher: callouts to RB-01's POST /alert, the daemon's only new I/O.

* The type numbers are never hard-coded. At start, and every
  rb01.mapping_poll_s, GET alertsMapping.json and find each EVENT_TYPE_RALT_*
  row by its Id in the "en-US" list: the row index is the type. A missing row
  silences that height and is logged once. Rows added by other plans move
  nothing here.
* POST {"Type": n, "Title": "", "Tts": ""}: "Tts" is ALWAYS present. Left out,
  RB-01 would fill in the row's Text, rbvoice would speak it late and the
  display would stay silent (RB-HLR-ALR-350). It carries a text only when
  speech is tts for that height (config.speech_for).
* Timeout rb01.alert_timeout_s, no retry: a late callout is dropped, never
  replayed. At most callouts.max_per_s a second, a cap that only cuts nonsense.
* Each raise is logged with the sample time and the latency.

resolve_types, alert_body and RateLimit are pure; AlertPusher does the I/O.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque

from .callouts import FAIL, MINIMUMS, Call
from .config import speech_for

__all__ = ["row_id", "resolve_types", "alert_body", "RateLimit", "AlertPusher", "PREFIX", "MAX_AGE_S"]

log = logging.getLogger("rbradaraltimeter.alerts")

PREFIX = "EVENT_TYPE_RALT_"
#: A call older than this when it reaches the pusher is dropped, not spoken late.
MAX_AGE_S = 0.5


def row_id(call: Call) -> str:
    if call.kind == FAIL:
        return PREFIX + "FAIL"
    if call.kind == MINIMUMS:
        return PREFIX + "MINIMUMS"
    return f"{PREFIX}{call.height}"


def resolve_types(mapping) -> dict[str, int]:
    """{Id: type} for every EVENT_TYPE_RALT_* row of the en-US list."""
    rows = mapping.get("en-US") if isinstance(mapping, dict) else None
    out: dict[str, int] = {}
    if not isinstance(rows, list):
        return out
    for i, row in enumerate(rows):
        if isinstance(row, dict) and isinstance(row.get("Id"), str) and row["Id"].startswith(PREFIX):
            out.setdefault(row["Id"], i)
    return out


def alert_body(call: Call, types: dict[str, int], cfg_callouts: dict) -> dict | None:
    """The POST /alert body for a call, or None when its row is missing."""
    n = types.get(row_id(call))
    if n is None:
        return None
    tts = "" if call.kind == FAIL else speech_for(cfg_callouts, call.height)
    return {"Type": n, "Title": "", "Tts": tts}


class RateLimit:
    """At most n events in any window of `window` seconds."""

    def __init__(self, n: int, window: float = 1.0):
        self.n, self.window = n, window
        self.times: deque = deque()

    def allow(self, t: float) -> bool:
        while self.times and t - self.times[0] >= self.window:
            self.times.popleft()
        if len(self.times) >= self.n:
            return False
        self.times.append(t)
        return True


class AlertPusher:
    def __init__(self, cfg: dict, clock):
        self.cfg_rb01 = cfg["rb01"]
        self.cfg_callouts = cfg["callouts"]
        self.clock = clock
        self.types: dict[str, int] = {}
        self.mapping_loaded = False
        self.limit = RateLimit(int(cfg["callouts"]["max_per_s"]))
        self.missing_logged: set[str] = set()
        self._session = None
        self._tasks: set[asyncio.Task] = set()
        self.stats = {"raised": 0, "dropped_rate": 0, "dropped_late": 0, "no_row": 0, "failed": 0}

    async def _http(self):
        import aiohttp
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._session is not None:
            await self._session.close()

    def set_mapping(self, mapping) -> None:
        types = resolve_types(mapping)
        if types != self.types or not self.mapping_loaded:
            log.info("alert rows: %s", ", ".join(f"{k[len(PREFIX):]}={v}" for k, v in sorted(types.items()))
                     or "none (no EVENT_TYPE_RALT_* row in alertsMapping.json)")
        self.types, self.mapping_loaded = types, True
        self.missing_logged.clear()

    async def load_mapping(self) -> bool:
        import aiohttp
        try:
            session = await self._http()
            async with session.get(self.cfg_rb01["mapping_url"],
                                   timeout=aiohttp.ClientTimeout(total=3)) as r:
                r.raise_for_status()
                self.set_mapping(json.loads(await r.text()))
                return True
        except asyncio.CancelledError:
            raise
        except Exception as e:                       # noqa: BLE001
            log.warning("cannot read %s: %s", self.cfg_rb01["mapping_url"], e)
            return False

    async def poll_mapping(self) -> None:
        while True:
            ok = await self.load_mapping()
            await asyncio.sleep(self.cfg_rb01["mapping_poll_s"] if ok else 5.0)

    def push(self, call: Call, now: float) -> dict | None:
        """Raise one call now, in the background. Returns the body posted, or
        None when the call was dropped."""
        if now - call.t > MAX_AGE_S:
            self.stats["dropped_late"] += 1
            log.info("dropped late %s (%.2f s)", row_id(call), now - call.t)
            return None
        body = alert_body(call, self.types, self.cfg_callouts)
        if body is None:
            self.stats["no_row"] += 1
            rid = row_id(call)
            if rid not in self.missing_logged:
                self.missing_logged.add(rid)
                log.warning("no row %s in alertsMapping.json: that callout is silent", rid)
            return None
        if not call.test and not self.limit.allow(now):
            self.stats["dropped_rate"] += 1
            log.info("dropped %s: over %d callouts/s", row_id(call), self.limit.n)
            return None
        task = asyncio.get_running_loop().create_task(self._post(body, call))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return body

    async def _post(self, body: dict, call: Call) -> None:
        import aiohttp
        t0 = self.clock()
        try:
            session = await self._http()
            async with session.post(self.cfg_rb01["alert_url"], data=json.dumps(body),
                                    headers={"Content-Type": "application/json"},
                                    timeout=aiohttp.ClientTimeout(total=self.cfg_rb01["alert_timeout_s"])) as r:
                text = await r.text()
                if r.status != 200:
                    raise RuntimeError(f"HTTP {r.status}: {text.strip()[:100]}")
            self.stats["raised"] += 1
            log.info("raised %s type %d%s, h %s ft, sample to POST %.0f ms, POST %.0f ms",
                     row_id(call), body["Type"], " (test)" if call.test else "",
                     "-" if call.h is None else f"{call.h:.1f}",
                     (t0 - call.t) * 1000, (self.clock() - t0) * 1000)
        except asyncio.CancelledError:
            raise
        except Exception as e:                       # noqa: BLE001
            self.stats["failed"] += 1
            log.warning("POST /alert %s failed, not retried: %s", row_id(call), e or type(e).__name__)
