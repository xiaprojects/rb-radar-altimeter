"""The callout engine, through Core, on the sim.py profiles: every row of the
test table in docs/RALT-IF-v1.0.md, "Callouts"."""

import copy
import csv
import json
import os
import unittest

from rbradaraltimeter import sim
from rbradaraltimeter.callouts import FAIL, HEIGHT, MINIMUMS, CalloutEngine
from rbradaraltimeter.config import load
from rbradaraltimeter.core import Core
from rbradaraltimeter.sources import Q_OK, Airfields, GpsFieldSource, Sample

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def recorded(name):
    """A cut of a real flight (tools/cut_fixture.py): situation rows and fields."""
    with open(os.path.join(FIXTURES, name + ".csv"), encoding="utf-8") as f:
        lines = [line for line in f if not line.startswith("#")]
    rows = [{k: float(v) for k, v in r.items() if v != ""} for r in csv.DictReader(lines)]
    with open(os.path.join(FIXTURES, name + ".fields.json"), encoding="utf-8") as f:
        fields = json.load(f)
    return rows, fields


def fly_recorded(name, cfg=None):
    """The rows through gps_field and Core, as the daemon and the replay do."""
    cfg = cfg or load(None)
    rows, fields = recorded(name)
    src = GpsFieldSource(cfg["sensor"]["gps_field"], Airfields(fields))
    core = Core(cfg)
    core.set_source(src.code, src.stale_s)
    for r in rows:
        core.tick(r["t"])
        core.on_situation(r["t"], r)
        s = src.compute(r["t"], r)
        if s is not None:
            core.on_sample(s)
    return core.calls

FULL = [200, 100, 50, 40, 30, 20, 10]


def fly(pts, rate=20, noise=0.0, cfg=None, seed=1):
    """Feed a profile to a Core as the sim source does; return the calls."""
    core = Core(cfg or load(None))
    for t, h, gs, roll, pitch in sim.sample_profile(pts, rate, noise, seed):
        if h is not None:
            core.on_sample(Sample(t, h, Q_OK, "sim", gs, roll, pitch))
        core.tick(t)
    return core.calls


def heights(calls):
    return [c.height for c in calls if c.kind == HEIGHT]


class ProfileTest(unittest.TestCase):
    def test_approach_500_fpm(self):
        self.assertEqual(heights(fly(sim.approach(500))), FULL)

    def test_approach_1200_fpm_every_call(self):
        self.assertEqual(heights(fly(sim.approach(1200))), FULL)

    def test_two_crossings_in_one_step_speak_only_the_lower(self):
        # 1200 fpm at 1 Hz: 20 ft a sample, so 50 and 40 (or 30 and 20) fall in one step.
        calls = heights(fly(sim.approach(1200), rate=1))
        self.assertEqual(calls, sorted(calls, reverse=True), "out of order")
        self.assertEqual(len(calls), len(set(calls)), "a height twice")
        self.assertLess(len(calls), len(FULL), "every call at 1 Hz and 20 ft a step?")
        self.assertIn(200, calls)

    def test_flare_level_at_8_to_12_ft(self):
        self.assertEqual(heights(fly(sim.approach(500, flare_s=4))), FULL)

    def test_go_around_from_30_ft_then_second_approach(self):
        self.assertEqual(heights(fly(sim.go_around())), [200, 100, 50, 40, 30] + FULL)

    def test_touch_and_go_full_list_each_circuit(self):
        self.assertEqual(heights(fly(sim.touch_and_go(2))), FULL * 3)

    def test_low_pass_at_60_ft(self):
        self.assertEqual(heights(fly(sim.low_pass())), [200, 100])

    def test_climb_after_take_off(self):
        self.assertEqual(fly(sim.takeoff()), [])

    def test_jitter_around_40_ft(self):
        calls = heights(fly(sim.jitter_at(40, 3)))
        self.assertEqual(calls, [200, 100, 50, 40])

    def test_dropout_25_to_12_ft(self):
        self.assertEqual(heights(fly(sim.dropout())), [200, 100, 50, 40, 30, 10])

    def test_bank_45_on_base_at_300_ft(self):
        cfg = load(None)
        core = Core(cfg)
        valid = []
        for t, h, gs, roll, pitch in sim.sample_profile(sim.bank_on_base(), 20):
            core.on_sample(Sample(t, h, Q_OK, "sim", gs, roll, pitch))
            core.tick(t)
            if roll > 40:
                valid.append(core.status_payload()["raltvalid"])
        self.assertEqual(core.calls, [])
        self.assertTrue(valid and not any(valid), "valid in a 45 deg bank")

    def test_taxi_with_a_noisy_sensor(self):
        self.assertEqual(fly(sim.taxi(), noise=5.0), [])

    def test_noise_does_not_repeat_calls(self):
        for seed in range(5):
            self.assertEqual(heights(fly(sim.approach(500), noise=1.5, seed=seed)), FULL, f"seed {seed}")


class RecordedTest(unittest.TestCase):
    """Real test aircraft flights from roastbeef/test-data, at the logged 1 Hz."""

    def test_aerobatics_at_400_to_3400_ft_over_a_field(self):
        """20261121104724: loops and rolls over Delfina, 9 min, inside gps_field's 3 NM."""
        rows, _ = recorded("aerobatics-20261121")
        self.assertGreater(max(abs(r["AHRSRoll"]) for r in rows if abs(r["AHRSRoll"]) < 400), 150)
        self.assertEqual(fly_recorded("aerobatics-20261121"), [])

    def test_recorded_approach_to_montemelino(self):
        """20261206142449: no AHRS in this log (roll 3276.7), every call at 1 Hz."""
        self.assertEqual(heights(fly_recorded("approach-20261206")), FULL)


class RuleTest(unittest.TestCase):
    def test_fail_once_when_the_sensor_stops_on_final(self):
        pts = [(0.0, 600.0, 70, 0, 0)]
        sim.segment(pts, 5, 600)
        sim.segment(pts, (600 - 150) / (500 / 60), 150)
        sim.segment(pts, 6, None)                     # the sensor stops at 150 ft
        calls = fly(pts)
        self.assertEqual([c.kind for c in calls], [HEIGHT, FAIL])

    def test_no_fail_above_the_arm_height(self):
        pts = [(0.0, 600.0, 70, 0, 0)]
        sim.segment(pts, 5, 600)
        sim.segment(pts, 6, None)
        self.assertEqual(fly(pts), [])

    def test_minimums(self):
        cfg = load(None)
        cfg["callouts"]["minimums_ft"] = 150
        calls = fly(sim.approach(500), cfg=cfg)
        self.assertEqual([(c.kind, c.height) for c in calls][:3],
                         [(HEIGHT, 200), (MINIMUMS, 150), (HEIGHT, 100)])

    def test_minimums_on_a_callout_height_speaks_minimums(self):
        cfg = load(None)
        cfg["callouts"]["minimums_ft"] = 100
        calls = fly(sim.approach(500), cfg=cfg)
        self.assertEqual([(c.kind, c.height) for c in calls][:2], [(HEIGHT, 200), (MINIMUMS, 100)])

    def test_callouts_off_says_nothing_and_keeps_the_state(self):
        cfg = load(None)
        cfg["callouts"]["enabled"] = False
        self.assertEqual(fly(sim.approach(500), cfg=cfg), [])

    def test_level_crossing_is_not_spoken_later(self):
        """A crossing that fails the sink gate is gone, not kept for later."""
        e = CalloutEngine(load(None)["callouts"])
        t = 0.0
        for i in range(60):                       # arm: 400 ft for 3 s
            e.step(t, 400.0, 0.0, 70, True)
            t += 0.05
        calls = []
        calls += e.step(t, 201.0, -50.0, 70, True)       # (a jump is still a sample pair)
        calls += e.step(t + 0.05, 199.0, -50.0, 70, True)   # crosses 200 at -50 fpm: silent
        calls += e.step(t + 0.10, 201.0, 0.0, 70, True)
        calls += e.step(t + 0.15, 198.0, -800.0, 70, True)  # crosses again, fast: still fired
        self.assertEqual(calls, [])

    def test_the_arm_needs_ground_speed(self):
        e = CalloutEngine(load(None)["callouts"])
        for i in range(100):
            e.step(i * 0.05, 400.0, 0.0, 20, True)
        self.assertEqual(e.highest_armed(), 0)

    def test_the_config_is_not_changed(self):
        cfg = load(None)
        before = copy.deepcopy(cfg)
        fly(sim.approach(500), cfg=cfg)
        self.assertEqual(cfg, before)


if __name__ == "__main__":
    unittest.main()
