"""What the addon does with samples and bridge values. Synchronous and
clock-free: no I/O happens here, time is a parameter, so the tests and
tools/replay_sqlite.py drive it directly.

Core owns: the setpoints (raltenable, raltcallouts), the commands, the
validity of the height (fresh, in range, bank and pitch within limits), the
installation offset, the filtered rate, and the callout engine. What it decides
to say goes into `calls`, which the daemon drains to the alert pusher.
"""

from __future__ import annotations

import math
from collections import deque

from .callouts import HEIGHT, MINIMUMS, Call, CalloutEngine
from .protocol import (
    CMD_PING, CMD_SOURCE, CMD_TESTCALL, CMD_ZERO, KEY_ACK, KEY_ARG, KEY_ARMED, KEY_CALLOUTS,
    KEY_CALLOUTS_ACTIVE, KEY_CMD, KEY_ENABLE, KEY_ENABLE_ACTIVE, KEY_FT, KEY_LAST, KEY_OFFSET,
    KEY_RC, KEY_RET, KEY_SEQ, KEY_SOURCE, KEY_STATUS, KEY_VALID, KEY_VS, MAX_EXACT, RC_BAD_ARG,
    RC_OK, RC_REFUSED, RC_STALE, RC_UNKNOWN, SOURCE_CODES, SOURCE_NAMES, SOURCE_RADAR,
    STATUS_FAULT, STATUS_NO_SENSOR, STATUS_OUT_OF_RANGE, STATUS_RUNNING, STATUS_STOPPED,
)
from .sources import Q_FAULT, Q_NO_SENSOR, Q_OK, Q_OUT_OF_RANGE, Sample

__all__ = ["Core", "int_key", "response", "ON_GROUND_KT", "ON_GROUND_S", "FLIGHT_STATE_S"]

#: ZERO and TESTCALL need the aircraft stopped: under this ground speed ...
ON_GROUND_KT = 5.0
#: ... for this long.
ON_GROUND_S = 10.0
#: A situation older than this tells nothing about ground speed or attitude.
FLIGHT_STATE_S = 2.0
#: The largest offset ZERO accepts: an antenna is not 50 ft above the wheels.
MAX_OFFSET_FT = 50.0


def int_key(frame: dict, key: str) -> int | None:
    """Read an integer key. RB-01 sends float32 values, so 5 may arrive as
    4.9999999: round, never truncate."""
    v = frame.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return round(v)


def response(seq: int, rc: int, ret: float) -> dict[str, float]:
    return {KEY_ACK: seq, KEY_RC: rc, KEY_RET: ret}


def _num(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def slope_fpm(hist) -> float | None:
    """Least-squares slope of (t, h) in ft/min, None with too little data."""
    n = len(hist)
    if n < 2 or hist[-1][0] - hist[0][0] < 0.4:
        return None
    mt = sum(t for t, _ in hist) / n
    mh = sum(h for _, h in hist) / n
    sxx = sum((t - mt) ** 2 for t, _ in hist)
    if sxx <= 0:
        return None
    return sum((t - mt) * (h - mh) for t, h in hist) / sxx * 60.0


#: Stratux sends 3276.7 for an attitude it does not have (no AHRS); as
#: windestimator.js, anything beyond 360 degrees is "unknown".
ATTITUDE_INVALID = 360.0


def _attitude(v) -> float | None:
    v = _num(v)
    return v if v is not None and abs(v) <= ATTITUDE_INVALID else None


class Core:
    """The addon's state. Owned by the event loop: no lock."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.enabled = cfg["sensor"]["enabled"]
        self.callouts_on = cfg["callouts"]["enabled"]
        self.source = SOURCE_CODES[cfg["sensor"]["source"]]
        self.offsets = {code: 0.0 for code in SOURCE_NAMES}
        self.offsets[SOURCE_RADAR] = float(cfg["sensor"]["radar"]["offset_ft"])
        self.stale_s = cfg["sensor"]["stale_s"]
        self.engine = CalloutEngine(cfg["callouts"])
        self.calls: list[Call] = []
        self.last_seq = 0
        self.calls_total = 0
        # flight state, from /situation or from the sim
        self.gs: float | None = None
        self.roll: float | None = None
        self.pitch: float | None = None
        self.state_t: float | None = None
        self.state_from_source = False
        self.slow_since: float | None = None
        # the height
        self.quality = Q_NO_SENSOR
        self.sample_t: float | None = None
        self.enabled_at: float | None = None
        self.raw: float | None = None
        self.h: float | None = None
        self.valid = False
        self.vs: float | None = None
        self.ref: str | None = None
        self.hist: deque = deque()
        self.stale = False
        self.requested_source: int | None = None   # SOURCE asked for, the daemon swaps

    # -- inputs ----------------------------------------------------------------
    def on_situation(self, t: float, frame: dict) -> None:
        """A ws /situation frame: ground speed and attitude."""
        if self.state_from_source:
            return                   # the sim brings its own
        self._flight_state(t, _num(frame.get("GPSGroundSpeed")),
                           _attitude(frame.get("AHRSRoll")), _attitude(frame.get("AHRSPitch")))

    def _flight_state(self, t: float, gs, roll, pitch) -> None:
        self.gs, self.roll, self.pitch, self.state_t = gs, roll, pitch, t
        if gs is not None and gs < ON_GROUND_KT:
            if self.slow_since is None:
                self.slow_since = t
        else:
            self.slow_since = None

    def _fresh_state(self, t: float) -> bool:
        return self.state_t is not None and t - self.state_t <= FLIGHT_STATE_S

    def on_ground(self, t: float) -> bool:
        return (self._fresh_state(t) and self.slow_since is not None
                and t - self.slow_since >= ON_GROUND_S)

    def attitude_ok(self, t: float) -> bool:
        """Bank and pitch within limits. Unknown attitude (no AHRS) is not held
        against the height."""
        if not self._fresh_state(t):
            return True
        v = self.cfg["validity"]
        return ((self.roll is None or abs(self.roll) <= v["max_bank_deg"])
                and (self.pitch is None or abs(self.pitch) <= v["max_pitch_deg"]))

    def on_sample(self, s: Sample) -> list[Call]:
        """One sample from the active source. Returns the calls it caused (also
        appended to self.calls when callouts are on)."""
        if not self.enabled:
            return []
        t = s.t
        if s.gs is not None:
            self.state_from_source = True
            self._flight_state(t, s.gs, s.roll, s.pitch)
        self.sample_t, self.quality, self.stale = t, s.quality, False
        gs = self.gs if self._fresh_state(t) else None
        out: list[Call] = []
        if s.quality == Q_OK and s.height_ft is not None:
            if s.ref != self.ref:
                # The height jumped (another field, another source): a gap.
                self.hist.clear()
                if self.ref is not None:
                    out += self.engine.step(t, None, None, gs, False, False)
                self.ref = s.ref
            self.raw = s.height_ft
            self.h = s.height_ft - self.offsets[self.source]
            self.hist.append((t, self.h))
            while self.hist and t - self.hist[0][0] > self.cfg["sensor"]["vs_window_s"]:
                self.hist.popleft()
            self.vs = slope_fpm(self.hist)
            self.valid = self.attitude_ok(t)
            out += self.engine.step(t, self.h, self.vs, gs, self.valid, False)
        else:
            self.raw = self.h = self.vs = None
            self.valid = False
            self.hist.clear()
            out += self.engine.step(t, None, None, gs, False, s.quality in (Q_FAULT, Q_NO_SENSOR))
        return self._emit(out)

    def tick(self, t: float) -> list[Call]:
        """Every loop turn: a source that went quiet makes the height stale, and
        a stale height is a fault the callout engine has to see."""
        if not self.enabled:
            return []
        if self.enabled_at is None:
            self.enabled_at = t
        last = self.sample_t if self.sample_t is not None else self.enabled_at
        if t - last <= self.stale_s:
            return []
        self.stale, self.valid = True, False
        self.raw = self.h = self.vs = None
        self.hist.clear()
        gs = self.gs if self._fresh_state(t) else None
        return self._emit(self.engine.step(t, None, None, gs, False, True))

    def _emit(self, calls: list[Call]) -> list[Call]:
        if calls and self.callouts_on:
            self.calls.extend(calls)
            self.calls_total += len(calls)
            return calls
        return []

    def set_source(self, code: int, stale_s: float) -> None:
        """The daemon swapped the source object: start the height afresh."""
        self.source, self.stale_s = code, stale_s
        self.state_from_source = False
        self.quality, self.sample_t, self.ref = Q_NO_SENSOR, None, None
        self.enabled_at = None
        self.raw = self.h = self.vs = None
        self.valid = False
        self.hist.clear()

    # -- output ----------------------------------------------------------------
    def status_code(self) -> int:
        if not self.enabled:
            return STATUS_STOPPED
        if self.stale or self.quality == Q_FAULT:
            return STATUS_FAULT
        if self.quality == Q_NO_SENSOR:
            return STATUS_NO_SENSOR if self.sample_t is not None else STATUS_RUNNING
        if self.quality == Q_OUT_OF_RANGE:
            return STATUS_OUT_OF_RANGE
        return STATUS_RUNNING

    def status_payload(self) -> dict[str, int]:
        """The status as it stands. publisher.py decides how much goes out."""
        valid = self.enabled and self.valid and self.h is not None
        return {
            KEY_STATUS: self.status_code(),
            KEY_SOURCE: self.source,
            KEY_FT: max(0, min(MAX_EXACT, round(self.h))) if valid else 0,
            KEY_VALID: int(valid),
            KEY_VS: max(-60000, min(60000, round(self.vs))) if valid and self.vs is not None else 0,
            KEY_ARMED: self.engine.highest_armed() if self.enabled else 0,
            KEY_LAST: self.engine.last_called,
            KEY_ENABLE_ACTIVE: int(self.enabled),
            KEY_CALLOUTS_ACTIVE: int(self.callouts_on),
            KEY_OFFSET: round(self.offsets[self.source] * 10),
        }

    # -- the bridge --------------------------------------------------------------
    def on_frame(self, frame: dict, live: bool, now: float = 0.0) -> dict[str, float] | None:
        """Apply one bridge frame: the whole float map, every addon's keys. Only
        RALT-IF keys are read; an absent key means no change.

        `live` is False for the state read with GET when the WebSocket connects:
        a command found there was sent while the addon could not see it and is
        never executed (docs/command-response.md, "Stale commands").

        Returns the response to post, or None.
        """
        for key, attr in ((KEY_ENABLE, "enabled"), (KEY_CALLOUTS, "callouts_on")):
            v = _num(frame.get(key))
            if v is not None:
                self._set(attr, v != 0)

        seq = int_key(frame, KEY_SEQ)
        if not live and not seq:
            self.last_seq = 0  # a fresh bridge (RB-01 restarted): its next raltseq 1 is new
        if not seq or seq == self.last_seq:
            return None  # no command, or the one handled: our echo or another addon's change
        self.last_seq = seq

        if not live:
            if int_key(frame, KEY_ACK) == seq:
                return None  # answered before this process started
            return response(seq, RC_STALE, 0)
        arg = _num(frame.get(KEY_ARG, 0))
        rc, ret = self._execute(int_key(frame, KEY_CMD) or 0, 0.0 if arg is None else arg, now)
        return response(seq, rc, ret)

    def _execute(self, cmd: int, arg: float, now: float) -> tuple[int, float]:
        integer = math.isfinite(arg) and arg == math.trunc(arg) and abs(arg) <= MAX_EXACT
        if cmd == CMD_PING:
            return (RC_OK, int(arg)) if integer else (RC_BAD_ARG, 0)
        if cmd == CMD_ZERO:
            fresh = (self.raw is not None and not self.stale and self.quality == Q_OK
                     and self.sample_t is not None and now - self.sample_t <= self.stale_s)
            if not self.on_ground(now) or not fresh or abs(self.raw) > MAX_OFFSET_FT:
                return RC_REFUSED, 0
            self.offsets[self.source] = self.raw
            self.h = 0.0
            self.hist.clear()
            return RC_OK, round(self.raw * 10)
        if cmd == CMD_TESTCALL:
            heights = [int(h) for h in self.cfg["callouts"]["heights_ft"]]
            mins = int(self.cfg["callouts"]["minimums_ft"])
            if not integer or (int(arg) not in heights and not (mins and int(arg) == mins)):
                return RC_BAD_ARG, 0
            if not self.on_ground(now):
                return RC_REFUSED, 0
            kind = MINIMUMS if mins and int(arg) == mins and int(arg) not in heights else HEIGHT
            self.calls.append(Call(now, kind, int(arg), self.h, test=True))
            return RC_OK, int(arg)
        if cmd == CMD_SOURCE:
            if not integer or int(arg) not in SOURCE_NAMES:
                return RC_BAD_ARG, 0
            self.requested_source = int(arg)
            return RC_OK, int(arg)
        return RC_UNKNOWN, 0

    def _set(self, attr: str, on: bool) -> None:
        if getattr(self, attr) == on:
            return
        setattr(self, attr, on)
        if attr == "enabled":
            self.enabled_at = None
            self.sample_t = None
            self.stale = False
            self.raw = self.h = self.vs = None
            self.valid = False
            self.hist.clear()
            if not on:
                self.quality = Q_NO_SENSOR
