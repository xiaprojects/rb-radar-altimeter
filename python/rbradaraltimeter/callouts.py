"""The callout engine: which height to speak, and when. Pure: no I/O, no clock,
time is a parameter, so tests/test_callouts.py drives it sample by sample.

The rules (docs/RALT-IF-v1.0.md, "Callouts"):

* All heights are ARMED once the height has been above arm_above_ft for
  arm_for_s with the aircraft airborne (ground speed >= min_ground_speed_kt).
  That starts an "approach".
* A height c is crossed when prev_h > c >= h, prev_h being the previous valid
  sample. Every armed height crossed in a step becomes FIRED; only the LOWEST
  of them is spoken, and only when the gates hold: descending at
  min_sink_fpm or more, airborne, and valid for valid_for_s. A crossing that
  fails a gate is not spoken later: one crossing, one chance. A late call is
  worse than none.
* A gap (not valid) forgets prev_h: no crossing across a gap, and the heights
  passed during it are FIRED in silence.
* During an approach a height re-arms when the height climbs above
  c + max(rearm_margin_ft, c * rearm_margin_pct / 100): go-around, bounce,
  touch-and-go.
* Landed (ground speed under min_ground_speed_kt with the height under
  landed_below_ft for landed_for_s, or for TAXI_S whatever the height reads):
  every height FIRED and the approach over, until the next arm.
* A sensor fault for fail_after_s, while a height is armed and the last valid
  height was under arm_above_ft, gives one FAIL per approach. An attitude that
  makes the height invalid is not a fault.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Call", "CalloutEngine", "HEIGHT", "MINIMUMS", "FAIL", "TAXI_S"]

HEIGHT, MINIMUMS, FAIL = "height", "minimums", "fail"

#: Seconds under min_ground_speed_kt after which the aircraft has landed, whatever
#: the height reads (a GPS height on the ground is +-20 ft, never under 3 ft).
TAXI_S = 10.0


@dataclass(frozen=True)
class Call:
    t: float          # the sample time that triggered it
    kind: str         # HEIGHT, MINIMUMS or FAIL
    height: int       # ft; 0 for FAIL
    h: float | None = None   # the height read at that sample
    test: bool = False       # raised by TESTCALL, not by a crossing


class CalloutEngine:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        targets = [(int(h), HEIGHT) for h in cfg["heights_ft"]]
        if cfg["minimums_ft"] > 0:
            targets.append((int(cfg["minimums_ft"]), MINIMUMS))
        # Highest first; on a tie MINIMUMS sorts after the height, so it is the one spoken.
        self.targets = sorted(targets, key=lambda x: (-x[0], x[1] == MINIMUMS))
        self.armed = {t: False for t in self.targets}
        self.approach = False
        self.prev_h: float | None = None
        self.valid_since: float | None = None
        self.above_since: float | None = None
        self.slow_since: float | None = None
        self.fault_since: float | None = None
        self.fail_sent = False
        self.last_valid_h: float | None = None
        self.last_called = 0

    # -- what the status shows -------------------------------------------------
    def highest_armed(self) -> int:
        return max((h for (h, _k), a in self.armed.items() if a), default=0)

    def _rearm_level(self, c: int) -> float:
        return c + max(self.cfg["rearm_margin_ft"], c * self.cfg["rearm_margin_pct"] / 100.0)

    # -- one sample ------------------------------------------------------------
    def step(self, t: float, h: float | None, vs: float | None, gs: float | None,
             valid: bool, fault: bool = False) -> list[Call]:
        """One sample. h in ft (None when there is none), vs in fpm (negative
        descending, None when unknown), gs in kt (None when unknown). `fault`
        tells a failed sensor from a height made invalid by attitude or range."""
        cfg = self.cfg
        calls: list[Call] = []
        airborne = gs is not None and gs >= cfg["min_ground_speed_kt"]
        self._landed(t, h if valid else None, gs, airborne)

        if not valid or h is None:
            self.prev_h = None
            self.valid_since = None
            self.above_since = None
            if fault:
                if self.fault_since is None:
                    self.fault_since = t
                if (not self.fail_sent and cfg["fail_alert"] and self.highest_armed() > 0
                        and self.last_valid_h is not None and self.last_valid_h < cfg["arm_above_ft"]
                        and t - self.fault_since >= cfg["fail_after_s"]):
                    self.fail_sent = True
                    calls.append(Call(t, FAIL, 0, None))
            else:
                self.fault_since = None
            return calls

        self.fault_since = None
        self.last_valid_h = h
        if self.valid_since is None:
            self.valid_since = t

        # Arm everything once well above the highest call, airborne.
        if h > cfg["arm_above_ft"] and airborne:
            if self.above_since is None:
                self.above_since = t
            if t - self.above_since >= cfg["arm_for_s"]:
                if not self.approach or not all(self.armed.values()):
                    for k in self.armed:
                        self.armed[k] = True
                self.approach = True
                self.fail_sent = False
        else:
            self.above_since = None

        prev = self.prev_h
        if prev is None:
            # The first sample after a gap: whatever was passed meanwhile is gone.
            for k in self.targets:
                if self.armed[k] and h < k[0]:
                    self.armed[k] = False
        else:
            crossed = [k for k in self.targets if self.armed[k] and prev > k[0] >= h]
            if crossed:
                for k in crossed:
                    self.armed[k] = False
                gates = (t - self.valid_since >= cfg["valid_for_s"] and airborne
                         and vs is not None and vs <= -cfg["min_sink_fpm"])
                if gates:
                    lowest = crossed[-1]
                    calls.append(Call(t, lowest[1], lowest[0], h))
                    self.last_called = lowest[0]

        if self.approach:
            for k in self.targets:
                if not self.armed[k] and h > self._rearm_level(k[0]):
                    self.armed[k] = True

        self.prev_h = h
        return calls

    def _landed(self, t: float, h: float | None, gs: float | None, airborne: bool) -> None:
        if gs is None or airborne:
            self.slow_since = None
            return
        if self.slow_since is None:
            self.slow_since = t
        slow_for = t - self.slow_since
        low = h is not None and h < self.cfg["landed_below_ft"]
        if (low and slow_for >= self.cfg["landed_for_s"]) or slow_for >= TAXI_S:
            if self.approach or any(self.armed.values()):
                for k in self.armed:
                    self.armed[k] = False
            self.approach = False
