#!/usr/bin/env python3
"""A stand-in for RB-01's float bridge and alert API, to develop the addon without a Pi.

    python3 tools/mock_bridge.py                 # http://127.0.0.1:8080
    python3 tools/mock_bridge.py --port 9000 --verbose
    python3 tools/mock_bridge.py --hmi ../roastbeef --add-ralt-rows

It behaves as roastbeef does (main/managementinterface.go, main/bridge.go,
main/uibroadcast.go), quirks included, so code that works here works there:

* POST /bridge/float takes a JSON object of numbers. One string, bool, null or
  nested value and the WHOLE POST is dropped, answered 200 like RB-01 does.
* Values are stored as float32.
* After a POST that changed something, the WHOLE map goes to every
  /bridge/float/ws client. Nothing is sent on connect, nothing for a POST that
  changed nothing, and the server never reads what a client sends.
* GET /bridge/float returns the whole map.

It also counts what it did: GET /mock/stats.

The radar altimeter addon needs four more of RB-01's services, mocked as
roastbeef has them (main/managementinterface.go):

* POST /alert {"Type": n, "Title": "...", "Tts": "..."} answers {"Id": n}, and
  400 when Type is not a row of the en-US list of alertsMapping.json
  (alertTypeDefined). Every alert is recorded: GET /mock/alerts.
* GET /settings/alertsMapping.json and /settings/db.airfields.json: from the
  roastbeef checkout given with --hmi, else a built-in mapping and no fields.
  --add-ralt-rows appends the EVENT_TYPE_RALT_* rows when the mapping has none
  (a roastbeef from before the radar altimeter rows).
* ws /situation sends `situation` every 100 ms, with the fix time moved on as
  a GPS with a fix does, and ws /status sends `status` every second. By default
  an aircraft parked on the ground; tests and tools set mock.situation.

With --hmi it also serves RB-01's own HMI from a roastbeef checkout, with this
repository's web/ laid over RB-01/addons/, so the plate can be developed on a
computer: open http://127.0.0.1:8080/RB-01/#/addons/radaraltimeter

    python3 tools/mock_bridge.py --hmi ../roastbeef

Every other REST call of the HMI gets {} and every other WebSocket stays
silent: the instruments show nothing, the addon plate works.
Needs python3-aiohttp.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import mimetypes
import os
import struct
import time

from aiohttp import WSMsgType, web

log = logging.getLogger("mock_bridge")


def f32(v: float) -> float:
    """v as RB-01 holds it: rounded to float32."""
    return struct.unpack("<f", struct.pack("<f", v))[0]


def f32_json(v: float) -> float | int:
    """The shortest decimal that is the same float32, as Go's encoding/json writes it."""
    if v == int(v) and abs(v) < 1 << 53:
        return int(v)
    for digits in range(1, 10):
        s = float(f"{v:.{digits}g}")
        if f32(s) == v:
            return s
    return v


def decode_float_map(body: bytes) -> dict[str, float] | None:
    """map[string]float32 decoding, all or nothing. None means: drop the POST."""
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    out = {}
    for k, v in data.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None
        if abs(v) > 3.4028234663852886e38:
            return None  # Go: "cannot unmarshal number ... into Go value of type float32"
        out[k] = f32(v)
    return out


ADDON_WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web")

#: The rows the addon looks for (roastbeef web/settings/alertsMapping.json).
RALT_ROWS = [("500", "Five hundred"), ("200", "Two hundred"), ("100", "One hundred"), ("50", "Fifty"),
             ("40", "Forty"), ("30", "Thirty"), ("20", "Twenty"), ("10", "Ten"),
             ("MINIMUMS", "Minimums"), ("FAIL", "Radar altimeter failed")]
BUILTIN_MAPPING = {"en-US": [{"Text": "Warning", "Id": "EVENT_TYPE_UNKOWN_WARNING", "Icon": "warning",
                              "Sound": "generic_warning"}], "it-IT": []}
PARKED = {"GPSLastFixSinceMidnightUTC": 0.0, "GPSFixQuality": 1, "GPSLatitude": 0.0,
          "GPSLongitude": 0.0, "GPSAltitudeMSL": 0.0, "GPSGroundSpeed": 0.0, "GPSTrueCourse": 0.0,
          "GPSVerticalSpeed": 0.0, "AHRSRoll": 0.0, "AHRSPitch": 0.0}


def add_ralt_rows(mapping: dict) -> dict:
    """The mapping with the EVENT_TYPE_RALT_* rows appended where missing."""
    out = json.loads(json.dumps(mapping))
    for lang in ("en-US", "it-IT"):
        rows = out.setdefault(lang, [])
        have = {r.get("Id") for r in rows}
        for key, text in RALT_ROWS:
            rid = "EVENT_TYPE_RALT_" + key
            if rid not in have:
                if key == "FAIL":     # an ordinary warning, as in roastbeef
                    rows.append({"Text": text, "Id": rid, "Icon": "warning", "Sound": "generic_warning"})
                else:
                    rows.append({"Text": text, "Id": rid, "Icon": "info",
                                 "Sound": rid + ("_IT" if lang == "it-IT" else ""),
                                 "Group": "AUDIO_STATUS_AGL", "Transient": True})
    return out


class MockBridge:
    def __init__(self, verbose: bool = False, hmi: str | None = None, mapping: dict | None = None,
                 airfields: list | None = None, ralt_rows: bool = False):
        self.hmi = os.path.join(hmi, "web") if hmi else None
        if mapping is None:
            mapping = self._settings("alertsMapping.json", BUILTIN_MAPPING)
        self.mapping = add_ralt_rows(mapping) if ralt_rows else mapping
        self.airfields = airfields if airfields is not None else self._settings("db.airfields.json", [])
        self.alerts: list[dict] = []          # every accepted POST /alert, with "t" (time.monotonic)
        self.situation = dict(PARKED)
        self.status = {"Terrain_AglFt": 0, "Terrain_AglValid": False}
        self.route: list[dict] = []           # /autopilot, main/autopilot.go
        self.ap_active = False
        self.ap_to = {"Lat": 0, "Lon": 0, "Ele": 0, "Status": 0, "Cmt": ""}
        self.values: dict[str, float] = {}
        self.clients: set[web.WebSocketResponse] = set()
        self.verbose = verbose
        self.stats = {"gets": 0, "posts": 0, "dropped_posts": 0, "changed_posts": 0, "broadcasts": 0,
                      "frames_sent": 0, "bytes_sent": 0}

    def _settings(self, name: str, default):
        if self.hmi:
            with open(os.path.join(self.hmi, "settings", name), encoding="utf-8") as f:
                return json.load(f)
        return default

    def snapshot(self) -> str:
        return json.dumps({k: f32_json(v) for k, v in self.values.items()})

    async def set_values(self, values: dict[str, float]) -> bool:
        changed = False
        for k, v in values.items():
            if self.values.get(k) == v and k in self.values:
                continue
            self.values[k] = v
            changed = True
        if changed:
            await self.broadcast()
        return changed

    async def broadcast(self) -> None:
        frame = self.snapshot()
        self.stats["broadcasts"] += 1
        for ws in list(self.clients):
            try:
                await ws.send_str(frame)
                self.stats["frames_sent"] += 1
                self.stats["bytes_sent"] += len(frame)
            except Exception:                         # noqa: BLE001 - as uibroadcast.go: drop it
                self.clients.discard(ws)

    # -- handlers ----------------------------------------------------------------
    async def handle_float(self, request: web.Request) -> web.Response:
        if request.method == "POST":
            body = await request.read()
            self.stats["posts"] += 1
            values = decode_float_map(body)
            if values is None:
                self.stats["dropped_posts"] += 1
                log.warning("handleBridgeFloatSetRequest:error: dropped %s", body[:200])
            else:
                if self.verbose:
                    log.info("POST %s", body.decode(errors="replace"))
                if await self.set_values(values):
                    self.stats["changed_posts"] += 1
            return web.Response(text="", content_type="application/json")
        self.stats["gets"] += 1
        return web.Response(text=self.snapshot() + "\n", content_type="application/json")

    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(autoping=False)   # RB-01 sends no ping
        await ws.prepare(request)
        self.clients.add(ws)
        try:
            async for msg in ws:                     # RB-01 never reads: discard
                if msg.type == WSMsgType.ERROR:
                    break
        finally:
            self.clients.discard(ws)
        return ws

    async def handle_alert(self, request: web.Request) -> web.Response:
        """As handleAlertPost: Type must be a row of the en-US list."""
        try:
            req = json.loads(await request.read())
        except ValueError:
            req = None
        if not isinstance(req, dict):
            return web.Response(status=400, text='{"Error":"the body is not an alert"}\n')
        n = req.get("Type")
        if isinstance(n, bool) or not isinstance(n, int) or not 0 <= n < len(self.mapping.get("en-US", [])):
            return web.Response(status=400, text='{"Error":"Type is not a defined event type"}\n')
        row = self.mapping["en-US"][n]
        self.alerts.append({**req, "t": time.monotonic(), "Id": row.get("Id")})
        if self.verbose:
            log.info("ALERT %s %s", row.get("Id"), json.dumps(req))
        return web.Response(text='{"Id":%d}\n' % len(self.alerts), content_type="application/json")

    async def handle_mapping(self, request: web.Request) -> web.Response:
        return web.json_response(self.mapping)

    async def handle_airfields(self, request: web.Request) -> web.Response:
        return web.json_response(self.airfields)

    async def handle_alerts_log(self, request: web.Request) -> web.Response:
        return web.json_response(self.alerts)

    async def _push(self, request: web.Request, what, period: float) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(autoping=False)
        await ws.prepare(request)
        try:
            while not ws.closed:
                await ws.send_str(json.dumps(what()))
                await asyncio.sleep(period)
        except (ConnectionError, RuntimeError):
            pass
        return ws

    async def handle_situation(self, request: web.Request) -> web.WebSocketResponse:
        def frame():
            # A GPS with a fix: GPSLastFixSinceMidnightUTC moves on every frame.
            return {**self.situation, "GPSLastFixSinceMidnightUTC": round(time.time() % 86400, 2)}
        return await self._push(request, frame, 0.1)

    async def handle_autopilot(self, request: web.Request) -> web.StreamResponse:
        """As handleAutopilotRest: POST replaces the route (Ele is an int32), PUT engages,
        DELETE disengages and keeps the route, the WebSocket sends the status every second."""
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return await self._push(request, self.autopilot_step, 1.0)
        if request.method == "POST":
            route = await request.json()
            if all(isinstance(w.get("Ele", 0), int) for w in route):
                self.route = route
            else:
                log.warning("POST /autopilot dropped: Ele is not an integer")
            return web.json_response([])
        if request.method == "PUT":
            self.ap_active = self.ap_active or len(self.route) > 0
        elif request.method == "DELETE":
            self.ap_active = False
        return web.json_response(self.route)

    def autopilot_step(self) -> dict:
        """The TARGET of the route while engaged. Within 500 m the next one follows; the last is
        flown to until it is abeam, Status V after."""
        rmb = {"Status": "V", "Steer": "L", "Lat": 0, "Lon": 0, "Distance": 0}
        at = next((i for i, w in enumerate(self.route) if w.get("Status") == 1), None) if self.ap_active else None
        target = None if at is None else self.route[at]
        if target is not None:
            sit = self.situation
            north = (target["Lat"] - sit["GPSLatitude"]) * 60
            east = (target["Lon"] - sit["GPSLongitude"]) * 60 * math.cos(math.radians(target["Lat"]))
            self.ap_to = target
            rmb.update(Status="A", Lat=f32_json(target["Lat"]), Lon=f32_json(target["Lon"]),
                       Distance=math.hypot(north, east))
            leg_n, leg_e = 0.0, 0.0
            if at > 0:
                prev = self.route[at - 1]
                leg_n = target["Lat"] - prev["Lat"]
                leg_e = (target["Lon"] - prev["Lon"]) * math.cos(math.radians(target["Lat"]))
            last = at + 1 == len(self.route)
            if rmb["Distance"] * 1852 < 500 and (not last or north * leg_n + east * leg_e <= 0):
                target["Status"] = 2
                if not last:
                    self.route[at + 1]["Status"] = 1
        return {"Active": self.ap_active, "External": False, "To": self.ap_to, "GPRMB": rmb}

    async def handle_status(self, request: web.Request) -> web.WebSocketResponse:
        return await self._push(request, lambda: self.status, 1.0)

    async def handle_stats(self, request: web.Request) -> web.Response:
        return web.json_response({**self.stats, "clients": len(self.clients),
                                  "keys": len(self.values), "map_bytes": len(self.snapshot())})

    # -- --hmi: RB-01's web UI with this repository's plate laid over it ----------
    def _file(self, rel: str) -> str | None:
        """web/ of this repository first for RB-01/addons/, then roastbeef's web/."""
        roots = []
        if rel.startswith("RB-01/addons/"):
            roots.append((ADDON_WEB, rel[len("RB-01/addons/"):]))
        roots.append((self.hmi, rel))
        for root, sub in roots:
            path = os.path.realpath(os.path.join(root, sub))
            if path.startswith(os.path.realpath(root) + os.sep) and os.path.isfile(path):
                return path
        return None

    async def handle_addons(self, request: web.Request) -> web.Response:
        """As handleAddonsGet: one entry per addons/<name>.html."""
        names = set()
        for d in (os.path.join(self.hmi, "RB-01", "addons"), ADDON_WEB):
            names |= {f[:-5] for f in os.listdir(d) if f.endswith(".html")}
        return web.json_response([
            {"name": n, "js": f"addons/js/{n}.js", "hash": f"/addons/{n}",
             "html": f"addons/{n}.html", "controller": n[:1].upper() + n[1:] + "Ctrl"}
            for n in sorted(names)])

    async def handle_other(self, request: web.Request) -> web.StreamResponse:
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return await self.handle_silent_ws(request)
        rel = request.path.lstrip("/")
        if rel == "" or rel.endswith("/"):
            rel += "index.html"
        path = self._file(rel)
        if path is not None:
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            return web.FileResponse(path, headers={"Content-Type": ctype, "Cache-Control": "no-cache"})
        if request.method == "GET" and "." not in rel.rsplit("/", 1)[-1]:
            return web.json_response({})      # a REST call the mock does not know
        return web.Response(status=404)

    async def handle_silent_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(autoping=False)
        await ws.prepare(request)
        async for _ in ws:
            pass
        return ws

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_route("*", "/bridge/float", self.handle_float)
        app.router.add_get("/bridge/float/ws", self.handle_ws)
        app.router.add_get("/mock/stats", self.handle_stats)
        app.router.add_post("/alert", self.handle_alert)
        app.router.add_get("/mock/alerts", self.handle_alerts_log)
        app.router.add_get("/settings/alertsMapping.json", self.handle_mapping)
        app.router.add_get("/settings/db.airfields.json", self.handle_airfields)
        app.router.add_get("/situation", self.handle_situation)
        app.router.add_get("/status", self.handle_status)
        app.router.add_route("*", "/autopilot", self.handle_autopilot)
        if self.hmi:
            app.router.add_get("/addons", self.handle_addons)
            app.router.add_route("*", "/{tail:.*}", self.handle_other)
        return app


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--verbose", action="store_true", help="log every POST")
    ap.add_argument("--hmi", metavar="ROASTBEEF", help="serve RB-01's HMI from this roastbeef checkout")
    ap.add_argument("--add-ralt-rows", action="store_true",
                    help="append the EVENT_TYPE_RALT_* rows to alertsMapping.json where missing")
    args = ap.parse_args()
    if args.hmi and not os.path.isfile(os.path.join(args.hmi, "web", "RB-01", "index.html")):
        ap.error(f"{args.hmi} is not a roastbeef checkout (no web/RB-01/index.html)")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    log.info("mock RB-01 bridge on http://%s:%d/bridge/float", args.host, args.port)
    if args.hmi:
        log.info("RB-01 HMI on http://%s:%d/RB-01/#/addons/radaraltimeter", args.host, args.port)
    mock = MockBridge(args.verbose, args.hmi, ralt_rows=args.add_ralt_rows)
    n = sum(1 for r in mock.mapping.get("en-US", []) if str(r.get("Id", "")).startswith("EVENT_TYPE_RALT_"))
    log.info("alertsMapping.json: %d rows, %d EVENT_TYPE_RALT_*; %d airfields",
             len(mock.mapping.get("en-US", [])), n, len(mock.airfields))
    web.run_app(mock.app(), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
