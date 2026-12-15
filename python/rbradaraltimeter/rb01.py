"""RB-01's own services the addon reads: ws /situation (ground speed and
attitude, and the GPS altitude for gps_field), ws /status (Terrain_AglFt for
gps_grid), and db.airfields.json.

Facts (roastbeef main/managementinterface.go): /situation writes the whole
mySituation every 100 ms whether the fix changed or not; /status writes
globalStatus every second. Neither reads what the client sends.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable

from .bridge import enable_tcp_keepalive

__all__ = ["listen_json", "fetch_json"]

log = logging.getLogger("rbradaraltimeter.rb01")


async def listen_json(url: str, on_message: Callable[[dict], None], name: str,
                      min_s: float = 0.5, max_s: float = 30.0) -> None:
    """Keep a WebSocket open with exponential backoff; every JSON object it
    sends goes to on_message. A bad frame is dropped, never fatal."""
    import websockets
    backoff = min_s
    while True:
        try:
            async with websockets.connect(url, ping_interval=None, close_timeout=0.5,
                                          max_size=1 << 20) as ws:
                enable_tcp_keepalive(ws.transport.get_extra_info("socket"))
                log.info("%s connected: %s", name, url)
                backoff = min_s
                async for message in ws:
                    try:
                        frame = json.loads(message)
                    except (ValueError, TypeError):
                        continue
                    if isinstance(frame, dict):
                        on_message(frame)
        except asyncio.CancelledError:
            raise
        except Exception as e:                       # noqa: BLE001
            log.warning("%s connection lost: %s", name, e)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2.0, max_s)


async def fetch_json(url: str, timeout_s: float = 5.0):
    import aiohttp
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_s)) as s:
        async with s.get(url) as r:
            r.raise_for_status()
            return json.loads(await r.text())
