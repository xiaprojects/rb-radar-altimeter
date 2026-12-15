"""Height sources. One interface: `read(now) -> list[Sample]`, every sample
since the last read in order, polled by the event loop every tick.

| source    | from                                                     | rate          |
|-----------|----------------------------------------------------------|---------------|
| sim       | sim.py profiles                                          | the tick      |
| gps_grid  | ws /status Terrain_AglFt while Terrain_AglValid          | 1 Hz          |
| gps_field | ws /situation GPSAltitudeMSL minus the nearest field's   | the GPS rate  |
|           | Ele (METRES in db.airfields.json) within max_distance_nm |               |
| radar     | a serial device, parsed by a Driver                      | the sensor's  |

The parsing and the arithmetic are pure and tested (tests/test_sources.py);
only RadarSource touches a device, through the event loop (add_reader), so a
slow sensor never blocks the bridge.
"""

from __future__ import annotations

import logging
import math
import os
import re
from dataclasses import dataclass

from . import sim
from .protocol import SOURCE_GPS_FIELD, SOURCE_GPS_GRID, SOURCE_RADAR, SOURCE_SIM

__all__ = ["Sample", "Q_OK", "Q_OUT_OF_RANGE", "Q_FAULT", "Q_NO_SENSOR", "Airfields",
           "SimSource", "GpsGridSource", "GpsFieldSource", "RadarSource", "Driver", "LineDriver",
           "make_driver", "M_TO_FT", "NM_M"]

log = logging.getLogger("rbradaraltimeter.sources")

Q_OK, Q_OUT_OF_RANGE, Q_FAULT, Q_NO_SENSOR = 0, 1, 2, 3
M_TO_FT = 1 / 0.3048
NM_M = 1852.0
EARTH_R = 6371008.8


@dataclass(frozen=True)
class Sample:
    t: float                     # when it was read (the caller's clock)
    height_ft: float | None      # raw, before the installation offset
    quality: int = Q_OK
    ref: str | None = None       # what the height is relative to; a change is a jump
    gs: float | None = None      # the sim brings its own flight state
    roll: float | None = None
    pitch: float | None = None


def _num(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


# ---------------------------------------------------------------------------
# Airfields (db.airfields.json: Lat, Lon in degrees, Ele in METRES)

def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Equirectangular: under 0.1 % off within 10 NM, which is all it is used for."""
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return EARTH_R * math.hypot(x, y)


class Airfields:
    def __init__(self, rows: list):
        self.rows = []
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict):
                continue
            lat, lon, ele = _num(r.get("Lat")), _num(r.get("Lon")), _num(r.get("Ele"))
            if lat is None or lon is None or ele is None:
                continue
            ident = str(r.get("ident") or r.get("gps_code") or f"{lat:.4f},{lon:.4f}")
            self.rows.append((ident, lat, lon, ele * M_TO_FT, r))

    def __len__(self) -> int:
        return len(self.rows)

    def within(self, lat: float, lon: float, max_m: float) -> list[tuple[float, tuple]]:
        out = []
        dlat = max_m / EARTH_R * 180 / math.pi
        for row in self.rows:
            if abs(row[1] - lat) > dlat:
                continue
            d = distance_m(lat, lon, row[1], row[2])
            if d <= max_m:
                out.append((d, row))
        out.sort(key=lambda x: x[0])
        return out

    def nearest(self, lat: float, lon: float, max_m: float):
        """(distance_m, (ident, lat, lon, ele_ft, row)) or None."""
        w = self.within(lat, lon, max_m)
        return w[0] if w else None


# ---------------------------------------------------------------------------
# Sources

class _Source:
    code = -1
    stale_s = 0.5

    MAX_PENDING = 64

    def __init__(self):
        self._new: list[Sample] = []

    def _put(self, s: Sample) -> None:
        self._new.append(s)
        if len(self._new) > self.MAX_PENDING:     # nobody reads: keep the newest
            del self._new[:-self.MAX_PENDING]

    def read(self, now: float) -> list[Sample]:
        s, self._new = self._new, []
        return s

    def on_situation(self, now: float, frame: dict) -> None:
        pass

    def on_status(self, now: float, frame: dict) -> None:
        pass

    def start(self, loop) -> None:
        pass

    def close(self) -> None:
        pass


class SimSource(_Source):
    """A sim.py profile, looped, sampled at every read."""
    code = SOURCE_SIM

    def __init__(self, now: float, profile: str = "circuits", noise_ft: float = 0.5, seed: int = 1):
        super().__init__()
        import random
        self.start_t = now
        self.pts = sim.profile(profile)
        self.length = sim.duration(self.pts)
        self.noise_ft = noise_ft
        self.rnd = random.Random(seed)

    def read(self, now: float) -> list[Sample]:
        h, gs, roll, pitch = sim.at(self.pts, (now - self.start_t) % self.length)
        if h is None:
            return []                # a dropout: nothing read, the sample goes stale
        h += self.rnd.uniform(-self.noise_ft, self.noise_ft)
        return [Sample(now, h, Q_OK, "sim", gs, roll, pitch)]


class GpsGridSource(_Source):
    """Terrain_AglFt from ws /status: GPS altitude above the elevation grid
    cell. The grid reads up to 755 ft low: it proves the chain, not 10 ft calls."""
    code = SOURCE_GPS_GRID

    def __init__(self, cfg: dict | None = None):
        super().__init__()
        self.stale_s = (cfg or {}).get("stale_s", 3.0)

    def on_status(self, now: float, frame: dict) -> None:
        agl = _num(frame.get("Terrain_AglFt"))
        if "Terrain_AglValid" not in frame and agl is None:
            return                   # an RB-01 without the terrain fields: nothing to say
        if frame.get("Terrain_AglValid") and agl is not None:
            self._put(Sample(now, agl, Q_OK, "grid"))
        else:
            self._put(Sample(now, None, Q_OUT_OF_RANGE))


class GpsFieldSource(_Source):
    """GPS MSL altitude minus the elevation of the nearest field within
    max_distance_nm. The field is kept until another is nearer by
    switch_margin_nm, so two strips close together do not make the height jump."""
    code = SOURCE_GPS_FIELD

    def __init__(self, cfg: dict, airfields: Airfields | None):
        super().__init__()
        self.cfg = cfg
        self.stale_s = cfg.get("stale_s", 2.0)
        self.airfields = airfields
        self.field = None            # (ident, lat, lon, ele_ft, row)
        self.last_fix: float | None = None

    def set_airfields(self, airfields: Airfields) -> None:
        self.airfields = airfields
        self.field = None

    def compute(self, now: float, frame: dict) -> Sample | None:
        """The sample for one situation frame, or None when the fix is not new."""
        fix = _num(frame.get("GPSLastFixSinceMidnightUTC"))
        if fix is not None and fix == self.last_fix:
            return None              # /situation repeats the last fix every 100 ms
        self.last_fix = fix
        lat, lon = _num(frame.get("GPSLatitude")), _num(frame.get("GPSLongitude"))
        alt = _num(frame.get("GPSAltitudeMSL"))
        quality = frame.get("GPSFixQuality", 1)
        if not quality or lat is None or lon is None or alt is None or (lat == 0 and lon == 0):
            return Sample(now, None, Q_FAULT)
        if not self.airfields:
            return Sample(now, None, Q_NO_SENSOR)
        max_m = self.cfg["max_distance_nm"] * NM_M
        best = self.airfields.nearest(lat, lon, max_m)
        if best is None:
            self.field = None
            return Sample(now, None, Q_OUT_OF_RANGE)
        if self.field is not None and best[1][0] != self.field[0]:
            d_cur = distance_m(lat, lon, self.field[1], self.field[2])
            if d_cur <= max_m and best[0] + self.cfg["switch_margin_nm"] * NM_M > d_cur:
                best = (d_cur, self.field)
        self.field = best[1]
        return Sample(now, alt - self.field[3], Q_OK, self.field[0])

    def on_situation(self, now: float, frame: dict) -> None:
        s = self.compute(now, frame)
        if s is not None:
            self._put(s)


# ---------------------------------------------------------------------------
# Radar: a Driver parses the bytes, RadarSource owns the device.

class Driver:
    """What a radar driver does. TODO(D1): the builder's sensor is not known
    yet. Subclass this for its frame format (binary frames, a CAN message, a
    checksum) and register it in make_driver(); LineDriver covers any sensor
    that prints one number per line.

    feed() gets the bytes as they arrive, in any split, and returns one entry
    per complete reading: the height in FEET, or None for "no target"
    (beyond the sensor's range)."""
    name = "base"

    def feed(self, data: bytes) -> list[float | None]:
        raise NotImplementedError


class LineDriver(Driver):
    """One reading per line, ASCII: '12.34', 'D=12.34 m', ... A number in the
    given unit, found by `regex` (its first group) or as the first number on
    the line. 'inf', 'nan', '-', '---' or an empty number mean no target. A line
    with no number is ignored and counted."""
    name = "line"
    UNITS = {"m": M_TO_FT, "ft": 1.0, "cm": M_TO_FT / 100}
    NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
    NO_TARGET = re.compile(r"^\s*(inf|\+inf|nan|-+|no target)\s*$", re.IGNORECASE)
    MAX_LINE = 128

    def __init__(self, unit: str = "m", regex: str = ""):
        self.scale = self.UNITS[unit]
        self.regex = re.compile(regex) if regex else None
        self.buf = b""
        self.bad_lines = 0

    def parse_line(self, line: str) -> tuple[bool, float | None]:
        """(understood, feet or None)."""
        if self.regex is not None:
            m = self.regex.search(line)
            text = m.group(1) if m and m.groups() else (m.group(0) if m else None)
            if text is None:
                return False, None
        else:
            text = line
        if self.NO_TARGET.match(text):
            return True, None
        m = self.NUMBER.search(text)
        if m is None:
            return False, None
        v = float(m.group(0))
        if not math.isfinite(v):
            return True, None
        return True, v * self.scale

    def feed(self, data: bytes) -> list[float | None]:
        self.buf += data
        out: list[float | None] = []
        while True:
            i = min((p for p in (self.buf.find(b"\n"), self.buf.find(b"\r")) if p >= 0), default=-1)
            if i < 0:
                if len(self.buf) > self.MAX_LINE:
                    self.buf = b""   # garbage without an end of line: start again
                    self.bad_lines += 1
                return out
            raw, self.buf = self.buf[:i], self.buf[i + 1:]
            if not raw.strip():
                continue
            ok, ft = self.parse_line(raw.decode("ascii", errors="replace"))
            if ok:
                out.append(ft)
            else:
                self.bad_lines += 1


def make_driver(cfg_radar: dict) -> Driver:
    name = cfg_radar["driver"]
    if name == "line":
        return LineDriver(cfg_radar["unit"], cfg_radar["regex"])
    raise ValueError(f"unknown radar driver {name!r} (known: line)")


BAUDS = (9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600)


class RadarSource(_Source):
    """The sensor on a serial device, raw 8N1, read through the event loop."""
    code = SOURCE_RADAR
    REOPEN_S = 5.0

    def __init__(self, cfg_radar: dict, stale_s: float, driver: Driver | None = None, clock=None):
        super().__init__()
        self.cfg = cfg_radar
        self.stale_s = stale_s
        self.driver = driver or make_driver(cfg_radar)
        self.clock = clock
        self.fd: int | None = None
        self.loop = None
        self.open_failed_at: float | None = None
        self.readings = 0

    def to_sample(self, now: float, ft: float | None) -> Sample:
        if ft is None or ft > self.cfg["max_range_ft"]:
            return Sample(now, None, Q_OUT_OF_RANGE)
        return Sample(now, max(ft, self.cfg["min_range_ft"]), Q_OK, "radar")

    def start(self, loop) -> None:
        self.loop = loop
        self._open(None)

    def _open(self, now: float | None) -> None:
        import termios
        try:
            fd = os.open(self.cfg["device"], os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as e:
            if self.open_failed_at is None:
                log.warning("radar: cannot open %s: %s", self.cfg["device"], e)
            self.open_failed_at = now if now is not None else 0.0
            self._put(Sample(now or 0.0, None, Q_NO_SENSOR))
            return
        try:
            if os.isatty(fd):
                attrs = termios.tcgetattr(fd)
                baud = int(self.cfg["baud"])
                speed = getattr(termios, f"B{baud}", None) if baud in BAUDS else None
                if speed is None:
                    raise ValueError(f"unsupported baud {baud}")
                attrs[0] = 0                                  # iflag: raw
                attrs[1] = 0                                  # oflag
                attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
                attrs[3] = 0                                  # lflag: no echo, no canonical
                attrs[4] = attrs[5] = speed
                termios.tcsetattr(fd, termios.TCSANOW, attrs)
        except (OSError, ValueError, termios.error) as e:
            log.warning("radar: cannot configure %s: %s", self.cfg["device"], e)
            os.close(fd)
            self.open_failed_at = now if now is not None else 0.0
            self._put(Sample(now or 0.0, None, Q_NO_SENSOR))
            return
        self.fd, self.open_failed_at = fd, None
        log.info("radar: %s open, driver %s", self.cfg["device"], self.driver.name)
        if self.loop is not None:
            self.loop.add_reader(fd, self._readable)

    def _readable(self) -> None:
        now = self.clock() if self.clock else 0.0
        try:
            data = os.read(self.fd, 4096)
        except BlockingIOError:
            return
        except OSError as e:
            log.warning("radar: read failed: %s", e)
            data = b""
        if not data:                 # unplugged
            self.close()
            self.open_failed_at = now
            self._put(Sample(now, None, Q_NO_SENSOR))
            return
        self.feed(now, data)

    def feed(self, now: float, data: bytes) -> None:
        for ft in self.driver.feed(data):
            self.readings += 1
            self._put(self.to_sample(now, ft))

    def read(self, now: float) -> list[Sample]:
        if self.fd is None and self.loop is not None and (
                self.open_failed_at is None or now - self.open_failed_at >= self.REOPEN_S):
            self._open(now)
        return super().read(now)

    def close(self) -> None:
        if self.fd is not None:
            if self.loop is not None:
                try:
                    self.loop.remove_reader(self.fd)
                except (ValueError, OSError):
                    pass
            os.close(self.fd)
            self.fd = None
