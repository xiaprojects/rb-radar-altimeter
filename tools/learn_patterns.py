#!/usr/bin/env python3
"""Learn circuit sides and heights from flight logs: layers L2 and L3 of the
pattern estimator (docs/pattern-estimator.md).

    python3 tools/learn_patterns.py                          # ../roastbeef/test-data -> patterns.learned.json
    python3 tools/learn_patterns.py --out web/settings/patterns.learned.json LOG.sqlite...

L2, own arrivals: every landing of this aircraft (flightdata.find_landings),
its runway end (the landing track), and its downwind leg in the 400 s before:
the side, the height above the field and the offset from the runway.

L3, traffic: every FLARM/OGN/ADS-B target in the logs' traffic table whose
track ends at a field (below 300 ft above it within 1 NM, or on the ground)
after flying there below 1500 ft: the same three things from its track.
Traffic altitude is what the target reports (pressure altitude for most of
them), so L3 heights are +-300 ft; its sides are what matters. A target that
flies on top of the own aircraft (its own FLARM seen through OGN) is dropped.

The output, per field ident and runway end (the landing heading in degrees):

    {"version": 1, "generated": "...", "logs": 35,
     "fields": {"IT-0392": {"name": "Montemelino Airfield",
        "ends": {"300": {"own": {"L": 12, "R": 2, "alt_aal_ft": 950, "offset_nm": 0.55},
                         "traffic": {"L": 3, "R": 0, "alt_aal_ft": 1100, "offset_nm": 0.6}}}}}}

The estimator treats fewer than 5 samples as a hint, never as fact, and
patterns.json (L1) always wins over this file.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flightdata import (  # noqa: E402
    DEFAULT_ROASTBEEF, NM_M, angle_diff, distance_m, find_landings, find_logs, load_airfields,
    load_flight, runway_frame,
)


def circmean(angles):
    s = sum(math.sin(math.radians(a)) for a in angles)
    c = sum(math.cos(math.radians(a)) for a in angles)
    return math.degrees(math.atan2(s, c)) % 360


def end_key(track: float, db_heading) -> int:
    """The runway end a landing track belongs to: the database end it is
    closest to, else the track to the nearest 10 degrees."""
    if isinstance(db_heading, (int, float)):
        for h in (db_heading % 360, (db_heading + 180) % 360):
            if abs(angle_diff(track, h)) <= 45:
                return round(h) % 360
    return round(track / 10) * 10 % 360


def downwind(points, field_lat, field_lon, ele_ft, landing_track):
    """Side, median height above the field and offset of the downwind legs
    among points [(lat, lon, alt_ft, trk)], or None with fewer than 8 samples."""
    ys, hs = [], []
    for lat, lon, alt, trk in points:
        if trk is None or alt is None or abs(angle_diff(trk, landing_track + 180)) > 30:
            continue
        x, y = runway_frame(lat, lon, field_lat, field_lon, landing_track)
        aal = alt - ele_ft
        if 0.25 <= abs(y) <= 2.0 and abs(x) <= 2.5 and -200 < aal < 2500:
            ys.append(y)
            hs.append(aal)
    if len(ys) < 8:
        return None
    y = statistics.median(ys)
    return {"side": "L" if y > 0 else "R", "alt_aal_ft": statistics.median(hs), "offset_nm": abs(y)}


def own_arrivals(flight, airfields):
    out = []
    landings, _ = find_landings(flight["rows"], airfields)
    for ld in landings:
        if ld.get("landing_track") is None:
            continue
        pts = [(r["GPSLatitude"], r["GPSLongitude"], r["GPSAltitudeMSL"], r.get("GPSTrueCourse"))
               for r in flight["rows"] if ld["t"] - 400 <= r["t"] <= ld["t"] - 20]
        dw = downwind(pts, ld["field_lat"], ld["field_lon"], ld["ele_ft"], ld["landing_track"])
        if dw:
            out.append((ld["field"], end_key(ld["landing_track"], ld.get("db_heading")), dw))
    return out


def traffic_arrivals(flight, airfields):
    own = {int(r["t"]): r for r in flight["rows"]}
    by_id: dict = {}
    for p in flight["traffic"]:
        by_id.setdefault(p["id"], []).append(p)
    out = []
    for tid, pts in by_id.items():
        pts.sort(key=lambda p: p["t"])
        # Its own FLARM seen through OGN: on top of the own aircraft most of the time.
        same = 0
        for p in pts:
            o = own.get(int(p["t"]))
            if o and distance_m(p["lat"], p["lon"], o["GPSLatitude"], o["GPSLongitude"]) < 300:
                same += 1
        if same > 0.3 * len(pts):
            continue
        last_arrival = -1e9
        for i, p in enumerate(pts):
            if p["t"] - last_arrival < 600:
                continue
            near = airfields.nearest(p["lat"], p["lon"], 1.0 * NM_M)
            if near is None:
                continue
            d, (ident, flat, flon, ele_ft, row) = near
            low = p["ground"] or (p["alt"] is not None and p["alt"] - ele_ft < 300)
            if not low:
                continue
            before = [q for q in pts[:i] if p["t"] - 400 <= q["t"] < p["t"] and not q["ground"]]
            if len(before) < 20 or not any(q["alt"] is not None and q["alt"] - ele_ft < 1500 for q in before):
                continue
            final = [q["trk"] for q in before if q["t"] >= p["t"] - 60 and q["trk"] is not None
                     and distance_m(q["lat"], q["lon"], flat, flon) < 2 * NM_M]
            if len(final) < 3:
                continue
            trk = circmean(final)
            dw = downwind([(q["lat"], q["lon"], q["alt"], q["trk"]) for q in before], flat, flon, ele_ft, trk)
            last_arrival = p["t"]
            if dw:
                out.append((ident, end_key(trk, row.get("heading")), dw))
    return out


def merge(result, names, ident, end, layer, dw):
    f = result.setdefault(ident, {"name": names.get(ident, ""), "ends": {}})
    e = f["ends"].setdefault(str(end), {})
    x = e.setdefault(layer, {"L": 0, "R": 0, "_alt": [], "_off": []})
    x[dw["side"]] += 1
    x["_alt"].append(dw["alt_aal_ft"])
    x["_off"].append(dw["offset_nm"])


def finish(result):
    for f in result.values():
        for e in f["ends"].values():
            for x in e.values():
                x["alt_aal_ft"] = round(statistics.median(x.pop("_alt")) / 10) * 10
                x["offset_nm"] = round(statistics.median(x.pop("_off")), 2)
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("logs", nargs="*", help="flight logs (default: every flight in ROASTBEEF/test-data)")
    ap.add_argument("--roastbeef", default=DEFAULT_ROASTBEEF)
    ap.add_argument("--out", default="patterns.learned.json")
    ap.add_argument("--no-traffic", action="store_true", help="L2 only")
    args = ap.parse_args()
    logs = args.logs or find_logs(args.roastbeef)
    rows, airfields = load_airfields(args.roastbeef)
    names = {r.get("ident"): r.get("name", "") for r in rows}
    result: dict = {}
    n_own = n_traffic = 0
    for path in logs:
        flight = load_flight(path, traffic=not args.no_traffic)
        for ident, end, dw in own_arrivals(flight, airfields):
            merge(result, names, ident, end, "own", dw)
            n_own += 1
        if not args.no_traffic:
            for ident, end, dw in traffic_arrivals(flight, airfields):
                merge(result, names, ident, end, "traffic", dw)
                n_traffic += 1
        print(f"{os.path.basename(path)}: {n_own} own, {n_traffic} traffic circuits so far", file=sys.stderr)
    out = {"version": 1, "generated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "logs": len(logs), "fields": finish(result)}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, sort_keys=True)
    print(f"{args.out}: {len(result)} fields, {n_own} own circuits (L2), {n_traffic} traffic circuits (L3)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
