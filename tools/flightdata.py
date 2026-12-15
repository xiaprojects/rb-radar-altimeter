"""Read RB-01 flight logs (datalog SQLite) for the replay and the pattern
learner. Standard library only.

roastbeef main/datalog.go writes mySituation about once a second, status every
30 s, and every traffic update. The columns follow the Go structs, so they are
discovered, never assumed. Files are opened read-only and immutable, so a log
with a -wal beside it is read as it stands and never modified.

    from flightdata import find_logs, load_flight, Airfields, TerrainGrid, find_landings
"""

from __future__ import annotations

import glob
import json
import math
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "python"))

from rbradaraltimeter.sources import M_TO_FT, NM_M, Airfields, distance_m  # noqa: E402

__all__ = ["find_logs", "load_flight", "Airfields", "TerrainGrid", "find_landings", "runway_frame",
           "angle_diff", "M_TO_FT", "NM_M", "distance_m", "DEFAULT_ROASTBEEF"]

DEFAULT_ROASTBEEF = os.path.join(HERE, "..", "..", "roastbeef")

SITUATION_COLUMNS = ["GPSLastFixSinceMidnightUTC", "GPSFixQuality", "GPSLatitude", "GPSLongitude",
                     "GPSAltitudeMSL", "GPSGroundSpeed", "GPSTrueCourse", "GPSVerticalSpeed",
                     "BaroPressureAltitude", "AHRSRoll", "AHRSPitch", "IndicatedAirSpeed"]
MIN_FAST_ROWS = 120        # a flight: more rows than this with GPSGroundSpeed > 45 kt
FAST_KT, SLOW_KT = 45.0, 30.0


def find_logs(roastbeef: str = DEFAULT_ROASTBEEF, min_fast_rows: int = MIN_FAST_ROWS) -> list[str]:
    """test-data/2026*/flightlog-*.sqlite with a flight in it, one per file name
    (the same file is in more than one folder)."""
    seen, out = set(), []
    for f in sorted(glob.glob(os.path.join(roastbeef, "test-data", "2026*", "flightlog-*.sqlite"))):
        name = os.path.basename(f)
        if name in seen:
            continue
        seen.add(name)
        try:
            db = connect(f)
            n = db.execute("select count(*) from mySituation where GPSGroundSpeed > ?", (FAST_KT,)).fetchone()[0]
            db.close()
        except sqlite3.Error:
            continue
        if n > min_fast_rows:
            out.append(f)
    return out


def connect(path: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)


def columns(db, table: str) -> list[str]:
    return [r[1] for r in db.execute(f"pragma table_info({table})")]


_TS = re.compile(r"(\d+)-(\d+)-(\d+) (\d+):(\d+):([\d.]+)")


def seconds_of_day(text: str) -> float | None:
    m = _TS.match(text or "")
    if not m:
        return None
    return int(m.group(4)) * 3600 + int(m.group(5)) * 60 + float(m.group(6))


def load_flight(path: str, traffic: bool = False) -> dict:
    """{"name", "rows": [situation dicts with "t"], "traffic": [...]}. "t" is
    GPSLastFixSinceMidnightUTC, unwrapped at midnight; rows without a fix or
    with a fix time that does not move are left out."""
    db = connect(path)
    have = set(columns(db, "mySituation"))
    cols = [c for c in SITUATION_COLUMNS if c in have]
    rows, last, wrap = [], None, 0.0
    for r in db.execute(f"select {', '.join(cols)} from mySituation order by id"):
        d = dict(zip(cols, r))
        t = d.get("GPSLastFixSinceMidnightUTC")
        if t is None or not d.get("GPSFixQuality") or not d.get("GPSLatitude"):
            continue
        if last is not None and t + wrap < last - 43200:
            wrap += 86400
        t += wrap
        if last is not None and t <= last:
            continue
        last = t
        d["t"] = t
        rows.append(d)
    out = {"name": os.path.basename(path), "path": path, "rows": rows, "traffic": []}
    if traffic and "traffic" in {r[0] for r in db.execute("select name from sqlite_master")}:
        tc = set(columns(db, "traffic"))
        want = [c for c in ("Icao_addr", "Tail", "Lat", "Lng", "Alt", "Track", "Speed", "Vvel", "OnGround",
                            "Timestamp", "Position_valid", "IsStratux") if c in tc]
        t0 = rows[0]["t"] if rows else 0
        day0 = math.floor(t0 / 86400) * 86400
        kept: dict = {}
        for r in db.execute(f"select {', '.join(want)} from traffic order by id"):
            d = dict(zip(want, r))
            if not d.get("Lat") or not d.get("Lng") or d.get("Position_valid") == 0 or d.get("IsStratux"):
                continue
            s = seconds_of_day(d.get("Timestamp"))
            if s is None:
                continue
            t = day0 + s
            if t < t0 - 43200:
                t += 86400
            key = d["Icao_addr"]
            if t - kept.get(key, -1e9) < 2.0:       # one position per target per 2 s
                continue
            kept[key] = t
            out["traffic"].append({"t": t, "id": key, "tail": d.get("Tail") or "", "lat": d["Lat"],
                                   "lon": d["Lng"], "alt": d.get("Alt"), "trk": d.get("Track"),
                                   "spd": d.get("Speed"), "vvel": d.get("Vvel"),
                                   "ground": bool(d.get("OnGround"))})
    db.close()
    return out


def load_airfields(roastbeef: str = DEFAULT_ROASTBEEF) -> tuple[list, Airfields]:
    with open(os.path.join(roastbeef, "web", "settings", "db.airfields.json"), encoding="utf-8") as f:
        rows = json.load(f)
    return rows, Airfields(rows)


class TerrainGrid:
    """roastbeef's elevation grid (settings/elevations.json, metres), looked up
    as main/terrain.go does: the cell at or south-west of the point."""

    def __init__(self, roastbeef: str = DEFAULT_ROASTBEEF):
        with open(os.path.join(roastbeef, "web", "settings", "synthview.json"), encoding="utf-8") as f:
            url = json.load(f)["elevationUrl"]
        with open(os.path.join(roastbeef, "web", url.lstrip("/")), encoding="utf-8") as f:
            d = json.load(f)
        self.data = d["terrainData"]
        p = d["planimetry"]
        self.lat0, self.lon0 = p["start"]["lat"], p["start"]["lon"]
        self.rows, self.cols = len(self.data), len(self.data[0])
        self.step_lat = (p["end"]["lat"] - self.lat0) / self.rows
        self.step_lon = (p["end"]["lon"] - self.lon0) / self.cols
        inclusive = (p["end"]["lat"] - self.lat0) / (self.rows - 1)
        if abs(inclusive - self.step_lon) < 1e-9:
            self.step_lat = inclusive

    def elevation_ft(self, lat: float, lon: float) -> float | None:
        i = math.floor((lat - self.lat0) / self.step_lat)
        j = math.floor((lon - self.lon0) / self.step_lon)
        if not (0 <= i < self.rows and 0 <= j < self.cols):
            return None
        return self.data[i][j] * 3.28084            # TERRAIN_FEET_PER_METER


def angle_diff(a: float, b: float) -> float:
    """a - b in (-180, 180]."""
    return (a - b + 180.0) % 360.0 - 180.0


def runway_frame(lat, lon, ref_lat, ref_lon, heading_deg):
    """(x, y) in NM: x along heading from the reference point, y to its LEFT."""
    north = (lat - ref_lat) * 60.0
    east = (lon - ref_lon) * 60.0 * math.cos(math.radians(ref_lat))
    h = math.radians(heading_deg)
    x = north * math.cos(h) + east * math.sin(h)
    y = north * math.sin(h) - east * math.cos(h)
    return x, y


def _circmean(angles):
    s = sum(math.sin(math.radians(a)) for a in angles)
    c = sum(math.cos(math.radians(a)) for a in angles)
    return math.degrees(math.atan2(s, c)) % 360.0


def find_landings(rows: list, airfields: Airfields, max_nm: float = 1.5, max_aal_ft: float = 200.0):
    """Every slow-down (GS from > 45 kt to < 30 kt), split into landings (near
    a field, near its elevation) and the rest (slow flight, aerobatics: the
    negative cases). Each landing carries the ground truth the pattern
    estimator is checked against: the field, the landing track, the runway end
    of db.airfields.json it matches, and the circuit side flown."""
    landings, others, fast = [], [], False
    for i, r in enumerate(rows):
        gs = r.get("GPSGroundSpeed") or 0
        if gs > FAST_KT:
            fast = True
        elif fast and gs < SLOW_KT:
            fast = False
            best = airfields.nearest(r["GPSLatitude"], r["GPSLongitude"], max_nm * NM_M * 4)
            ev = {"t": r["t"], "i": i, "lat": r["GPSLatitude"], "lon": r["GPSLongitude"]}
            if best is None:
                ev.update(field=None, d_nm=None, aal=None)
                others.append(ev)
                continue
            d, (ident, flat, flon, ele_ft, row) = best
            aal = r["GPSAltitudeMSL"] - ele_ft
            ev.update(field=ident, name=row.get("name", ""), d_nm=d / NM_M, aal=aal, ele_ft=ele_ft,
                      field_lat=flat, field_lon=flon, db_heading=row.get("heading"))
            if d / NM_M <= max_nm and aal <= max_aal_ft:
                ev.update(_landing_truth(rows, i, ev))
                landings.append(ev)
            else:
                others.append(ev)
    return landings, others


def _landing_truth(rows, i, ev) -> dict:
    t = rows[i]["t"]
    final = [r["GPSTrueCourse"] for r in rows if t - 20 <= r["t"] <= t - 2
             and (r.get("GPSGroundSpeed") or 0) > 35 and r.get("GPSTrueCourse") is not None]
    trk = _circmean(final) if final else None
    out = {"landing_track": trk, "end": None, "side": None, "db_aligned": None}
    if trk is None:
        return out
    h = ev.get("db_heading")
    if isinstance(h, (int, float)):
        end = h if abs(angle_diff(trk, h)) < 90 else (h + 180) % 360
        out["end"] = round(end) % 360
        out["db_aligned"] = abs(angle_diff(trk, end)) <= 30
    # The circuit side: where the downwind leg was, seen from the landing direction.
    ys = []
    for r in rows:
        if not (t - 400 <= r["t"] <= t - 20) or r.get("GPSTrueCourse") is None:
            continue
        if abs(angle_diff(r["GPSTrueCourse"], trk + 180)) > 30:
            continue
        x, y = runway_frame(r["GPSLatitude"], r["GPSLongitude"], ev["field_lat"], ev["field_lon"], trk)
        aal = r["GPSAltitudeMSL"] - ev["ele_ft"]
        if 0.25 <= abs(y) <= 2.0 and abs(x) <= 2.5 and aal < 2500:
            ys.append(y)
    if len(ys) >= 10:
        ys.sort()
        out["side"] = "L" if ys[len(ys) // 2] > 0 else "R"
    out["downwind_samples"] = len(ys)
    return out
