"""The I/O with RB-01's float bridge (docs/bridge-float.md).

Facts about RB-01 (roastbeef main/managementinterface.go, main/bridge.go,
main/uibroadcast.go) that this code is built around:

* POST /bridge/float decodes map[string]float32, all or nothing: one string,
  bool, null or nested value and the whole POST is dropped, with only a log line
  on RB-01. So everything posted is a finite number.
* /bridge/float/ws only pushes, and only after a POST changed a value. It says
  nothing on connect, hence the GET right after connecting.
* Each frame is the WHOLE map: every addon's keys and our own echoed back.
* No ping, pong or close frame: dead peers are found with TCP keepalive, and
  the library keepalive is off (it would tear a healthy link down).
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import socket
from collections.abc import Callable

__all__ = ["Bridge", "parse_frame", "enable_tcp_keepalive"]

log = logging.getLogger("rbradaraltimeter.bridge")


def parse_frame(text: str | bytes) -> dict | None:
    """One bridge frame as a dict, or None. Never raises: a bad frame must not
    drop the link."""
    try:
        data = json.loads(text)
    except (ValueError, TypeError) as e:
        log.warning("dropping bridge frame: %s", e)
        return None
    if not isinstance(data, dict):
        log.warning("dropping bridge frame: not an object")
        return None
    return data


def enable_tcp_keepalive(sock) -> None:
    if sock is None:
        return
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for name, value in (("TCP_KEEPIDLE", 10), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 3)):
            opt = getattr(socket, name, None)
            if opt is not None:
                sock.setsockopt(socket.IPPROTO_TCP, opt, value)
    except OSError as e:
        log.warning("TCP keepalive not enabled (%s)", e)


class Bridge:
    def __init__(self, cfg_bridge: dict):
        self.cfg = cfg_bridge
        self._session = None

    async def _http(self):
        import aiohttp
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.cfg["http_timeout_s"]))
        return self._session

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()

    async def post(self, payload: dict) -> None:
        """Send one payload. Non-finite values are refused here, because RB-01
        would drop the whole POST for them."""
        for k, v in payload.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ValueError(f"{k} is not a finite number: {v!r}")
        session = await self._http()
        async with session.post(self.cfg["rest_url"], data=json.dumps(payload),
                                headers={"Content-Type": "application/json"}) as r:
            await r.read()
            r.raise_for_status()

    async def get(self) -> dict:
        """The whole map RB-01 holds."""
        session = await self._http()
        async with session.get(self.cfg["rest_url"]) as r:
            r.raise_for_status()
            return parse_frame(await r.text()) or {}

    async def listen(self, on_frame: Callable[[dict, bool], None],
                     on_link: Callable[[bool], None]) -> None:
        """Keep a WebSocket open, with exponential backoff. on_frame(values, live)
        gets every frame; live is False for the state read with GET on connect."""
        import websockets
        backoff = self.cfg["ws_reconnect_min_s"]
        while True:
            connected = False
            try:
                async with websockets.connect(self.cfg["ws_url"], ping_interval=None,
                                              close_timeout=0.5) as ws:
                    enable_tcp_keepalive(ws.transport.get_extra_info("socket"))
                    connected = True
                    backoff = self.cfg["ws_reconnect_min_s"]
                    on_link(True)
                    log.info("bridge connected: %s", self.cfg["ws_url"])
                    # Subscribed first, so a change during the GET cannot be missed.
                    try:
                        on_frame(await self.get(), False)
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:               # noqa: BLE001
                        log.warning("could not read bridge state: %s", e)
                    async for message in ws:
                        frame = parse_frame(message)
                        if frame is not None:
                            on_frame(frame, True)
            except asyncio.CancelledError:
                raise
            except Exception as e:                       # noqa: BLE001
                log.warning("bridge connection lost: %s", e)
            finally:
                if connected:
                    on_link(False)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2.0, self.cfg["ws_reconnect_max_s"])
