#!/usr/bin/env python3
"""Drive an addon from the command line, as the RB-01 plate does.

    python3 tools/bridgectl.py get                        # the whole map
    python3 tools/bridgectl.py set raltenable=0           # one POST, any keys
    python3 tools/bridgectl.py watch ralt                 # print frames, keys starting ralt
    python3 tools/bridgectl.py cmd ping 42                # command, wait for the response
    python3 tools/bridgectl.py cmd zero                   # on the ground: zero the radar
    python3 tools/bridgectl.py cmd testcall 50            # on the ground: play one callout
    python3 tools/bridgectl.py cmd source 1               # 0 radar, 1 gps_field, 2 gps_grid, 3 sim
    python3 tools/bridgectl.py --url http://192.168.10.1 cmd ping 1   # a real RB-01

`cmd` is the reference client of docs/command-response.md: pick the next
sequence number from what the bridge holds, post command, argument and sequence
in ONE request, then wait on the WebSocket for raltack to equal it.
Needs python3-websockets for watch and cmd.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import urllib.request

PREFIX = "ralt"
COMMANDS = {"ping": 1, "zero": 2, "testcall": 3, "source": 4}
RC_NAMES = {0: "OK", 1: "UNKNOWN", 2: "BADARG", 3: "STALE", 4: "REFUSED"}
SEQ_MAX = 65535


def http_get(url: str) -> dict:
    with urllib.request.urlopen(url + "/bridge/float", timeout=2) as r:
        return json.loads(r.read() or b"{}")


def http_post(url: str, payload: dict) -> None:
    req = urllib.request.Request(url + "/bridge/float", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=2) as r:
        r.read()


def ws_url(url: str) -> str:
    return "ws" + url.removeprefix("http") + "/bridge/float/ws"


async def watch(url: str, prefix: str) -> None:
    import websockets
    async with websockets.connect(ws_url(url), ping_interval=None) as ws:
        print(f"watching {ws_url(url)}, keys starting '{prefix}'", file=sys.stderr)
        last: dict = {}
        async for msg in ws:
            frame = {k: v for k, v in json.loads(msg).items() if k.startswith(prefix)}
            changed = {k: v for k, v in frame.items() if last.get(k) != v}
            last = frame
            if changed:
                print(time.strftime("%H:%M:%S"), json.dumps(changed, sort_keys=True), flush=True)


async def command(url: str, code: int, arg: float, timeout: float, retried: bool = False) -> int:
    import websockets
    async with websockets.connect(ws_url(url), ping_interval=None) as ws:
        state = http_get(url)                       # after subscribing: no response is missed
        last = max(round(state.get(PREFIX + "seq", 0)), round(state.get(PREFIX + "ack", 0)))
        seq = last % SEQ_MAX + 1
        t0 = time.monotonic()
        http_post(url, {PREFIX + "cmd": code, PREFIX + "arg": arg, PREFIX + "seq": seq})
        try:
            async with asyncio.timeout(timeout):
                async for msg in ws:
                    frame = json.loads(msg)
                    if round(frame.get(PREFIX + "ack", -1)) == seq:
                        rc = round(frame.get(PREFIX + "rc", -1))
                        if rc == 3 and not retried:
                            # STALE: the addon connected as we sent. Ours is fresh: resend once.
                            print(f"seq {seq}: stale, sending again", file=sys.stderr)
                            return await command(url, code, arg, timeout, retried=True)
                        ms = (time.monotonic() - t0) * 1000
                        print(f"seq {seq}: rc {rc} {RC_NAMES.get(rc, '?')}, "
                              f"ret {frame.get(PREFIX + 'ret')}, {ms:.0f} ms")
                        return 0 if rc == 0 else 1
        except TimeoutError:
            pass
        print(f"seq {seq}: no response in {timeout} s (is the addon running?)", file=sys.stderr)
        return 2


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", default="http://127.0.0.1:8080", help="RB-01 base URL")
    sub = ap.add_subparsers(dest="what", required=True)
    sub.add_parser("get")
    p_set = sub.add_parser("set")
    p_set.add_argument("pairs", nargs="+", metavar="key=number")
    p_watch = sub.add_parser("watch")
    p_watch.add_argument("prefix", nargs="?", default=PREFIX)
    p_cmd = sub.add_parser("cmd")
    p_cmd.add_argument("command", help="ping, resetpeak, getsamples, or a number")
    p_cmd.add_argument("arg", nargs="?", type=float, default=0)
    p_cmd.add_argument("--timeout", type=float, default=2.0)
    args = ap.parse_args()
    url = args.url.rstrip("/")

    if args.what == "get":
        print(json.dumps(http_get(url), indent=2, sort_keys=True))
    elif args.what == "set":
        payload = {}
        for pair in args.pairs:
            k, _, v = pair.partition("=")
            payload[k] = float(v)
        http_post(url, payload)
    elif args.what == "watch":
        try:
            asyncio.run(watch(url, args.prefix))
        except KeyboardInterrupt:
            pass
    elif args.what == "cmd":
        code = COMMANDS.get(args.command.lower())
        if code is None:
            code = int(args.command)
        arg = int(args.arg) if args.arg == int(args.arg) else args.arg
        return asyncio.run(command(url, code, arg, args.timeout))
    return 0


if __name__ == "__main__":
    sys.exit(main())
