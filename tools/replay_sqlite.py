#!/usr/bin/env python3
"""Replay recorded RB-01 flights through the real Core, sources and callout
engine, and the pattern estimator, and report what they would have done.

    python3 tools/replay_sqlite.py                       # every flight in ../roastbeef/test-data
    python3 tools/replay_sqlite.py --rate 10             # also interpolated to 10 Hz
    python3 tools/replay_sqlite.py --flight 20261212140030 -v
    python3 tools/replay_sqlite.py --patterns            # + node tools/replay_patterns.js
    python3 tools/replay_sqlite.py --json out.json
    python3 tools/replay_sqlite.py --set validity.max_bank_deg=60   # any config value

Per flight: the landings found (GS from > 45 kt to < 30 kt within 1.5 NM and
200 ft of a field), the calls per landing in order, the calls outside a
landing (the window from 240 s before touchdown to 60 s after it), which must
be 0 in cruise, aerobatics and taxi, and the dropouts (valid lost below 300 ft
in a landing window).

Sources replayed:
  gps_field   GpsFieldSource on the recorded mySituation rows (1 Hz in the logs)
  gps_grid    GPS altitude minus roastbeef's elevation grid cell, computed as
              main/terrain.go does, per row (the status table holds
              Terrain_AglFt only every 30 s, too sparse to replay)
With --rate 10 each source also runs on the rows interpolated linearly to
10 Hz: what a 10 Hz GPS would give on the same path, NOT a measurement.

Time is the data clock (GPSLastFixSinceMidnightUTC): a flight replays in well
under a second. Standard library only (plus node for --patterns).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "python"))

from flightdata import (  # noqa: E402
    DEFAULT_ROASTBEEF, TerrainGrid, find_landings, find_logs, load_airfields, load_flight,
)
from rbradaraltimeter.callouts import FAIL  # noqa: E402
from rbradaraltimeter.config import load  # noqa: E402
from rbradaraltimeter.core import Core  # noqa: E402
from rbradaraltimeter.protocol import SOURCE_GPS_FIELD, SOURCE_GPS_GRID  # noqa: E402
from rbradaraltimeter.sources import Q_OK, Q_OUT_OF_RANGE, GpsFieldSource, Sample  # noqa: E402

WINDOW_BEFORE, WINDOW_AFTER = 240.0, 60.0
INTERP_KEYS = ("GPSLatitude", "GPSLongitude", "GPSAltitudeMSL", "GPSGroundSpeed", "GPSVerticalSpeed",
               "BaroPressureAltitude", "AHRSRoll", "AHRSPitch", "IndicatedAirSpeed")


def interpolate(rows: list, rate: float) -> list:
    """Rows at `rate` Hz, linear between recorded rows less than 1.6 s apart
    (a longer gap stays a gap). The course is interpolated on the circle."""
    out = []
    step = 1.0 / rate
    for a, b in zip(rows, rows[1:]):
        out.append(a)
        dt = b["t"] - a["t"]
        if dt > 1.6:
            continue
        n = int(round(dt / step))
        for k in range(1, n):
            f = k / n
            r = dict(a)
            r["t"] = a["t"] + f * dt
            r["GPSLastFixSinceMidnightUTC"] = r["t"]
            for key in INTERP_KEYS:
                if isinstance(a.get(key), (int, float)) and isinstance(b.get(key), (int, float)):
                    r[key] = a[key] + f * (b[key] - a[key])
            if a.get("GPSTrueCourse") is not None and b.get("GPSTrueCourse") is not None:
                d = (b["GPSTrueCourse"] - a["GPSTrueCourse"] + 180) % 360 - 180
                r["GPSTrueCourse"] = (a["GPSTrueCourse"] + f * d) % 360
            out.append(r)
    if rows:
        out.append(rows[-1])
    return out


class GridSource:
    """gps_grid as terrain.go computes Terrain_AglFt, for each row."""
    code = SOURCE_GPS_GRID
    stale_s = 3.0

    def __init__(self, grid: TerrainGrid):
        self.grid = grid

    def compute(self, t: float, frame: dict) -> Sample:
        e = self.grid.elevation_ft(frame["GPSLatitude"], frame["GPSLongitude"])
        if e is None:
            return Sample(t, None, Q_OUT_OF_RANGE)
        return Sample(t, frame["GPSAltitudeMSL"] - e, Q_OK, "grid")


def run_core(rows: list, source, cfg: dict) -> dict:
    """Feed rows to a Core with `source` (anything with compute(t, frame) ->
    Sample | None), as the daemon does. Returns the calls and a per-sample
    trace (t, h, valid, reason)."""
    core = Core(cfg)
    core.set_source(source.code, source.stale_s)
    trace = []
    for r in rows:
        t = r["t"]
        core.tick(t)                     # a gap in the log shows as stale first
        core.on_situation(t, r)
        s = source.compute(t, r)
        if s is None:
            continue
        core.on_sample(s)
        reason = "" if core.valid else ("attitude" if s.quality == Q_OK else
                                        {Q_OUT_OF_RANGE: "range"}.get(s.quality, "fault"))
        trace.append((t, core.h, core.valid, reason))
    return {"calls": core.calls, "trace": trace}


def describe_calls(calls) -> str:
    return " ".join("FAIL" if c.kind == FAIL else ("MIN" if c.kind == "minimums" else str(c.height))
                    for c in calls) or "-"


def analyse(flight: dict, landings: list, run: dict, airfields) -> dict:
    """Split the calls into landings and the rest; count dropouts."""
    windows = [(ld["t"] - WINDOW_BEFORE, ld["t"] + WINDOW_AFTER) for ld in landings]
    per_landing = [[] for _ in landings]
    outside = []
    rows_by_t = {r["t"]: r for r in flight["rows"]}
    for c in run["calls"]:
        for k, (a, b) in enumerate(windows):
            if a <= c.t <= b:
                per_landing[k].append(c)
                break
        else:
            r = rows_by_t.get(c.t) or min(flight["rows"], key=lambda x: abs(x["t"] - c.t))
            near = airfields.nearest(r["GPSLatitude"], r["GPSLongitude"], 3 * 1852)
            outside.append({"t": round(c.t, 1), "call": describe_calls([c]), "h": c.h and round(c.h),
                            "gs": round(r.get("GPSGroundSpeed") or 0), "roll": round(r.get("AHRSRoll") or 0),
                            "field": near[1][0] if near else None,
                            "d_nm": round(near[0] / 1852, 2) if near else None})
    dropouts = [0 for _ in landings]
    reasons = [dict() for _ in landings]
    prev_valid, prev_h = None, None
    for t, h, valid, reason in run["trace"]:
        if prev_valid and not valid and prev_h is not None and prev_h < 300:
            for k, (a, b) in enumerate(windows):
                if a <= t <= b:
                    dropouts[k] += 1
                    reasons[k][reason] = reasons[k].get(reason, 0) + 1
        prev_valid = valid
        if valid:
            prev_h = h
    return {"per_landing": per_landing, "outside": outside, "dropouts": dropouts, "reasons": reasons}


def touchdown_bias(flight: dict, ld: dict) -> float | None:
    """GPS height above the field's database elevation over the 10 s after
    the slow-down: what gps_field reads on the ground."""
    hs = [r["GPSAltitudeMSL"] - ld["ele_ft"] for r in flight["rows"] if ld["t"] <= r["t"] <= ld["t"] + 10]
    return round(statistics.median(hs)) if hs else None


def final_sink(flight: dict, ld: dict) -> int | None:
    """Mean sink in fpm from 100 ft to 20 ft above the field: how far a 1 Hz
    sample moves at the low calls."""
    pts = [(r["t"], r["GPSAltitudeMSL"] - ld["ele_ft"]) for r in flight["rows"]
           if ld["t"] - 120 <= r["t"] <= ld["t"]]
    hi = next((p for p in reversed(pts) if p[1] >= 100), None)
    lo = next((p for p in pts if hi and p[0] > hi[0] and p[1] <= 20), None)
    if not hi or not lo or lo[0] <= hi[0]:
        return None
    return round((hi[1] - lo[1]) / (lo[0] - hi[0]) * 60)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--roastbeef", default=DEFAULT_ROASTBEEF, help="roastbeef checkout (test-data, settings)")
    ap.add_argument("--flight", action="append", help="only logs whose name contains this (repeatable)")
    ap.add_argument("--rate", type=float, default=0, help="also replay interpolated to this rate (Hz)")
    ap.add_argument("--no-grid", action="store_true", help="skip gps_grid")
    ap.add_argument("--patterns", action="store_true", help="run the pattern estimator in node too")
    ap.add_argument("--patterns-args", default="", help="extra arguments for tools/replay_patterns.js")
    ap.add_argument("--set", action="append", default=[], metavar="SECTION.KEY=JSON",
                    help="override a config value, e.g. validity.max_bank_deg=45 (repeatable)")
    ap.add_argument("--export", metavar="DIR", help="keep the flights exported for the pattern estimator here "
                    "(then: node tools/replay_patterns.js --airfields DB DIR/*.json)")
    ap.add_argument("--json", help="write every result here")
    ap.add_argument("-v", "--verbose", action="store_true", help="every call outside a landing, every trace")
    args = ap.parse_args()

    logs = find_logs(args.roastbeef)
    if args.flight:
        logs = [f for f in logs if any(k in os.path.basename(f) for k in args.flight)]
    field_rows, airfields = load_airfields(args.roastbeef)
    grid = None if args.no_grid else TerrainGrid(args.roastbeef)
    cfg = load(None)
    for item in args.set:
        path, _, value = item.partition("=")
        section, _, key = path.partition(".")
        cfg[section][key] = json.loads(value)
    variants = [("gps_field", 0)] + ([("gps_grid", 0)] if grid else [])
    if args.rate:
        variants += [(name, args.rate) for name, _ in list(variants)]

    results = []
    if args.export:
        os.makedirs(args.export, exist_ok=True)
    export_dir = args.export or (tempfile.mkdtemp(prefix="ralt-replay-") if args.patterns else None)
    for path in logs:
        flight = load_flight(path, traffic=bool(export_dir))
        landings, others = find_landings(flight["rows"], airfields)
        res = {"flight": flight["name"], "rows": len(flight["rows"]), "landings": [], "slowdowns": len(others),
               "variants": {}}
        for ld in landings:
            res["landings"].append({k: ld.get(k) for k in ("t", "field", "name", "aal", "landing_track", "end",
                                                          "side", "db_aligned")}
                                   | {"bias_ft": touchdown_bias(flight, ld), "sink_fpm": final_sink(flight, ld)})
        for name, rate in variants:
            rows = interpolate(flight["rows"], rate) if rate else flight["rows"]
            src = (GpsFieldSource(cfg["sensor"]["gps_field"], airfields) if name == "gps_field"
                   else GridSource(grid))
            run = run_core(rows, src, cfg)
            a = analyse(flight, landings, run, airfields)
            key = name + (f"@{rate:g}Hz" if rate else "")
            res["variants"][key] = {
                "per_landing": [describe_calls(c) for c in a["per_landing"]],
                "outside": a["outside"], "dropouts": a["dropouts"], "dropout_reasons": a["reasons"],
                "calls": len(run["calls"]),
            }
        results.append(res)
        if export_dir:
            with open(os.path.join(export_dir, flight["name"] + ".json"), "w", encoding="utf-8") as f:
                json.dump({"name": flight["name"],
                           "rows": [[r["t"], r["GPSLatitude"], r["GPSLongitude"], r["GPSAltitudeMSL"],
                                     r.get("GPSGroundSpeed"), r.get("GPSTrueCourse"),
                                     r.get("GPSVerticalSpeed"), r.get("IndicatedAirSpeed"), r.get("AHRSRoll"),
                                     r.get("BaroPressureAltitude")]
                                    for r in flight["rows"]],
                           "traffic": flight["traffic"],
                           "landings": [{k: ld.get(k) for k in ("t", "field", "end", "side", "landing_track",
                                                                "db_aligned")} for ld in landings],
                           "slowdowns": [{k: o.get(k) for k in ("t", "field", "aal")} for o in others]}, f)

    print_report(results, [k for k in (results[0]["variants"] if results else [])], args.verbose)

    patterns = None
    if args.patterns:
        files = sorted(os.path.join(export_dir, f) for f in os.listdir(export_dir))
        cmd = ["node", os.path.join(HERE, "replay_patterns.js"), "--airfields",
               os.path.join(args.roastbeef, "web", "settings", "db.airfields.json"), "--json"]
        cmd += args.patterns_args.split() + files
        out = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if out.returncode != 0:
            print(out.stderr, file=sys.stderr)
            return 1
        patterns = json.loads(out.stdout)
        print_patterns(patterns)
        if not args.export:
            for f in files:
                os.unlink(f)
            os.rmdir(export_dir)

    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"callouts": results, "patterns": patterns}, f, indent=1)
    return 0


def print_report(results: list, keys: list, verbose: bool) -> None:
    print(f"\n{len(results)} flights, {sum(len(r['landings']) for r in results)} landings, "
          f"{sum(r['slowdowns'] for r in results)} slow-downs away from a runway (negative cases)\n")
    print("Calls per landing (gps_field and gps_grid at the recorded 1 Hz"
          + (", and interpolated" if any("@" in k for k in keys) else "") + ")")
    head = f"{'flight':16} {'field':8} {'bias':>5} {'sink':>5}  " + "  ".join(f"{k:24}" for k in keys)
    print(head)
    print("-" * len(head))
    for r in results:
        for i, ld in enumerate(r["landings"]):
            cells = []
            for k in keys:
                v = r["variants"][k]
                d = v["dropouts"][i]
                cells.append(f"{v['per_landing'][i] + (f' ({d} drop)' if d else ''):24}")
            print(f"{r['flight'][10:24]:16} {ld['field']:8} {ld['bias_ft']:>5} {ld['sink_fpm'] or '-':>5}  "
                  + "  ".join(cells))
    print("\nbias: gps_field height on the ground after touchdown (GPS altitude minus the database Ele), ft")
    print("sink: mean sink from 100 to 20 ft above the field, fpm\n")
    print("Totals per source")
    for k in keys:
        n_land = sum(len(r["landings"]) for r in results)
        full = sum(1 for r in results for s in r["variants"][k]["per_landing"] if s == "200 100 50 40 30 20 10")
        counts = {}
        for r in results:
            for s in r["variants"][k]["per_landing"]:
                for h in s.split():
                    counts[h] = counts.get(h, 0) + 1
        outside = sum(len(r["variants"][k]["outside"]) for r in results)
        drops = sum(sum(r["variants"][k]["dropouts"]) for r in results)
        print(f"  {k:16} full list {full}/{n_land}; per height " +
              " ".join(f"{h}:{counts.get(h, 0)}" for h in ("200", "100", "50", "40", "30", "20", "10", "FAIL"))
              + f"; outside landings {outside}; dropouts {drops}")
    for k in keys:
        rows = [(r["flight"], o) for r in results for o in r["variants"][k]["outside"]]
        if rows:
            print(f"\nCalls outside a landing window, {k}:")
            for name, o in rows if verbose else rows[:15]:
                print(f"  {name[10:24]} t={o['t']} {o['call']:>4} h={o['h']} gs={o['gs']} roll={o['roll']} "
                      f"near {o['field']} {o['d_nm']} NM")
            if not verbose and len(rows) > 15:
                print(f"  ... {len(rows) - 15} more (-v)")


def print_patterns(p: dict) -> None:
    print("\nPattern estimator (node tools/replay_patterns.js)")
    head = f"{'flight':16} {'field':8} {'correct3m':>9} {'lock@1NM':>8} {'switches':>8} {'end':>9} {'side':>7} {'leg@1NM':>8}"
    print(head)
    print("-" * len(head))
    for ld in p["landings"]:
        end = f"{ld['end_est']}/{ld['end_true']}" if ld["end_true"] is not None else f"{ld['end_est']}/-"
        side = f"{ld['side_est'] or '-'}/{ld['side_true'] or '-'}"
        print(f"{ld['flight'][10:24]:16} {ld['field']:8} {ld['correct_3min'] * 100:8.0f}% "
              f"{'yes' if ld['locked_1nm'] else 'NO':>8} {ld['switches_10min']:>8} {end:>9} {side:>7} "
              f"{ld.get('leg_1nm') or '-':>8}")
    s = p["summary"]
    print(f"\n  landings {s['landings']}: correct field >= 90 % of the last 3 min in {s['correct90']}, "
          f"locked by 1 NM in {s['locked']}, flapping (> 1 switch in 10 min) in {s['flapping']}, "
          f"runway end right {s['end_right']}/{s['end_known']}, side right {s['side_right']}/{s['side_known']}")
    print(f"  slow-downs away from a runway: {s['negatives']}, a field locked as LANDING at it: "
          f"{s['negative_landing_locks']}")


if __name__ == "__main__":
    sys.exit(main())
