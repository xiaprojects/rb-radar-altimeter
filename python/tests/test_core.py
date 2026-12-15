import unittest

from rbradaraltimeter.config import load
from rbradaraltimeter.core import ON_GROUND_S, Core, slope_fpm
from rbradaraltimeter.protocol import (
    CMD_PING, CMD_SOURCE, CMD_TESTCALL, CMD_ZERO, KEY_ACK, KEY_ARG, KEY_CALLOUTS,
    KEY_CALLOUTS_ACTIVE, KEY_CMD, KEY_ENABLE, KEY_ENABLE_ACTIVE, KEY_FT, KEY_OFFSET, KEY_RC,
    KEY_RET, KEY_SEQ, KEY_SOURCE, KEY_STATUS, KEY_VALID, KEY_VS, MAX_EXACT, RC_BAD_ARG, RC_OK,
    RC_REFUSED, RC_STALE, RC_UNKNOWN, SOURCE_GPS_FIELD, SOURCE_SIM, STATUS_FAULT,
    STATUS_NO_SENSOR, STATUS_OUT_OF_RANGE, STATUS_RUNNING, STATUS_STOPPED,
)
from rbradaraltimeter.sources import Q_FAULT, Q_NO_SENSOR, Q_OK, Q_OUT_OF_RANGE, Sample


def cmd(seq, code, arg=0, **extra):
    return {KEY_SEQ: seq, KEY_CMD: code, KEY_ARG: arg, **extra}


def parked(core, t0=0.0, seconds=ON_GROUND_S + 1, h=1.8):
    """The aircraft stopped on the ground, the sensor reading h."""
    t = t0
    while t <= t0 + seconds:
        core.on_situation(t, {"GPSGroundSpeed": 0.0, "AHRSRoll": 0.0, "AHRSPitch": 0.0})
        core.on_sample(Sample(t, h, Q_OK, "radar"))
        t += 0.1
    return t


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.c = Core(load(None))

    def assertResp(self, got, seq, rc, ret):
        self.assertEqual(got, {KEY_ACK: seq, KEY_RC: rc, KEY_RET: ret})

    def test_ping_echoes_the_argument(self):
        self.assertResp(self.c.on_frame(cmd(1, CMD_PING, 42), True), 1, RC_OK, 42)
        self.assertResp(self.c.on_frame(cmd(2, CMD_PING, -7), True), 2, RC_OK, -7)

    def test_ping_refuses_what_float32_cannot_carry(self):
        self.assertResp(self.c.on_frame(cmd(1, CMD_PING, 1.5), True), 1, RC_BAD_ARG, 0)
        self.assertResp(self.c.on_frame(cmd(2, CMD_PING, MAX_EXACT + 2), True), 2, RC_BAD_ARG, 0)

    def test_unknown_command(self):
        self.assertResp(self.c.on_frame(cmd(1, 99), True), 1, RC_UNKNOWN, 0)
        self.assertResp(self.c.on_frame({KEY_SEQ: 2}, True), 2, RC_UNKNOWN, 0)

    def test_a_command_is_executed_once(self):
        """The whole map comes back on every change: the same raltseq, many times."""
        self.assertResp(self.c.on_frame(cmd(5, CMD_PING, 1), True), 5, RC_OK, 1)
        self.assertIsNone(self.c.on_frame(cmd(5, CMD_PING, 1, **{KEY_ACK: 5, "otheraddonkey": 3}), True))

    def test_command_found_on_connect_is_stale(self):
        self.assertResp(self.c.on_frame(cmd(9, CMD_ZERO), False), 9, RC_STALE, 0)
        self.assertIsNone(self.c.on_frame(cmd(9, CMD_ZERO), True))

    def test_command_answered_before_a_restart_is_left_alone(self):
        self.assertIsNone(self.c.on_frame(cmd(9, CMD_ZERO, **{KEY_ACK: 9}), False))
        self.assertResp(self.c.on_frame(cmd(10, CMD_PING, 1), True), 10, RC_OK, 1)

    def test_a_fresh_bridge_forgets_the_last_seq(self):
        self.assertResp(self.c.on_frame(cmd(1, CMD_PING, 5), True), 1, RC_OK, 5)
        self.c.on_frame({}, False)
        self.assertResp(self.c.on_frame(cmd(1, CMD_PING, 6), True), 1, RC_OK, 6)

    def test_zero_on_the_ground(self):
        t = parked(self.c, h=1.8)
        self.assertResp(self.c.on_frame(cmd(1, CMD_ZERO), True, t), 1, RC_OK, 18)
        self.c.on_sample(Sample(t + 0.1, 1.8, Q_OK, "radar"))
        s = self.c.status_payload()
        self.assertEqual((s[KEY_OFFSET], s[KEY_FT]), (18, 0))

    def test_zero_refused_in_flight_or_too_soon(self):
        self.c.on_situation(0.0, {"GPSGroundSpeed": 80.0})
        self.c.on_sample(Sample(0.0, 500, Q_OK, "radar"))
        self.assertEqual(self.c.on_frame(cmd(1, CMD_ZERO), True, 0.0)[KEY_RC], RC_REFUSED)
        t = parked(self.c, 1.0, seconds=ON_GROUND_S - 2)
        self.assertEqual(self.c.on_frame(cmd(2, CMD_ZERO), True, t)[KEY_RC], RC_REFUSED)

    def test_zero_refused_without_a_reading(self):
        t = parked(self.c)
        self.c.on_sample(Sample(t, None, Q_FAULT))
        self.assertEqual(self.c.on_frame(cmd(1, CMD_ZERO), True, t)[KEY_RC], RC_REFUSED)

    def test_testcall_on_the_ground(self):
        t = parked(self.c)
        self.assertResp(self.c.on_frame(cmd(1, CMD_TESTCALL, 40), True, t), 1, RC_OK, 40)
        self.assertEqual([(c.height, c.test) for c in self.c.calls], [(40, True)])

    def test_testcall_refused_for_an_unknown_height_or_in_flight(self):
        t = parked(self.c)
        self.assertEqual(self.c.on_frame(cmd(1, CMD_TESTCALL, 45), True, t)[KEY_RC], RC_BAD_ARG)
        self.c.on_situation(t, {"GPSGroundSpeed": 60.0})
        self.assertEqual(self.c.on_frame(cmd(2, CMD_TESTCALL, 40), True, t)[KEY_RC], RC_REFUSED)
        self.assertEqual(self.c.calls, [])

    def test_source(self):
        self.assertResp(self.c.on_frame(cmd(1, CMD_SOURCE, SOURCE_SIM), True), 1, RC_OK, SOURCE_SIM)
        self.assertEqual(self.c.requested_source, SOURCE_SIM)
        self.assertEqual(self.c.on_frame(cmd(2, CMD_SOURCE, 7), True)[KEY_RC], RC_BAD_ARG)


class SetpointTest(unittest.TestCase):
    def test_enable_is_a_level(self):
        cfg = load(None)
        cfg["sensor"]["enabled"] = False
        c = Core(cfg)
        self.assertEqual(c.status_payload()[KEY_STATUS], STATUS_STOPPED)
        c.on_sample(Sample(0.0, 123, Q_OK))
        self.assertEqual(c.status_payload()[KEY_FT], 0)
        c.on_frame({KEY_ENABLE: 1}, True)
        c.on_sample(Sample(0.1, 123, Q_OK))
        s = c.status_payload()
        self.assertEqual((s[KEY_STATUS], s[KEY_ENABLE_ACTIVE], s[KEY_FT], s[KEY_VALID]),
                         (STATUS_RUNNING, 1, 123, 1))
        c.on_frame({"otheraddonkey": 1}, True)
        self.assertTrue(c.enabled, "an absent raltenable disabled the core")
        c.on_frame({KEY_ENABLE: 0}, True)
        s = c.status_payload()
        self.assertEqual((s[KEY_STATUS], s[KEY_FT], s[KEY_VALID]), (STATUS_STOPPED, 0, 0))

    def test_callouts_setpoint(self):
        c = Core(load(None))
        self.assertEqual(c.status_payload()[KEY_CALLOUTS_ACTIVE], 1)
        c.on_frame({KEY_CALLOUTS: 0}, True)
        self.assertEqual(c.status_payload()[KEY_CALLOUTS_ACTIVE], 0)
        self.assertEqual(c.status_payload()[KEY_ENABLE_ACTIVE], 1)


class HeightTest(unittest.TestCase):
    def test_status_codes(self):
        c = Core(load(None))
        c.set_source(SOURCE_GPS_FIELD, 2.0)
        self.assertEqual(c.status_payload()[KEY_SOURCE], SOURCE_GPS_FIELD)
        for q, want in ((Q_OUT_OF_RANGE, STATUS_OUT_OF_RANGE), (Q_FAULT, STATUS_FAULT),
                        (Q_NO_SENSOR, STATUS_NO_SENSOR), (Q_OK, STATUS_RUNNING)):
            c.on_sample(Sample(1.0, 10.0 if q == Q_OK else None, q))
            self.assertEqual(c.status_payload()[KEY_STATUS], want)

    def test_stale_is_a_fault(self):
        c = Core(load(None))
        c.on_sample(Sample(0.0, 100.0, Q_OK))
        c.tick(0.4)
        self.assertEqual(c.status_payload()[KEY_VALID], 1)
        c.tick(0.6)
        s = c.status_payload()
        self.assertEqual((s[KEY_STATUS], s[KEY_VALID], s[KEY_FT]), (STATUS_FAULT, 0, 0))

    def test_rate_is_filtered_and_signed(self):
        c = Core(load(None))
        for i in range(41):
            c.on_sample(Sample(i * 0.05, 500.0 - i * 0.05 * 10, Q_OK))   # -10 ft/s
        self.assertEqual(c.status_payload()[KEY_VS], -600)

    def test_slope(self):
        self.assertIsNone(slope_fpm([(0, 1)]))
        self.assertAlmostEqual(slope_fpm([(0, 0), (1, 10), (2, 20)]), 600)

    def test_bank_and_pitch_make_it_invalid(self):
        c = Core(load(None))
        c.on_situation(0.0, {"GPSGroundSpeed": 70.0, "AHRSRoll": 31.0, "AHRSPitch": 0.0})
        c.on_sample(Sample(0.0, 300.0, Q_OK))
        self.assertEqual(c.status_payload()[KEY_VALID], 0)
        c.on_situation(0.1, {"GPSGroundSpeed": 70.0, "AHRSRoll": 0.0, "AHRSPitch": -21.0})
        c.on_sample(Sample(0.1, 300.0, Q_OK))
        self.assertEqual(c.status_payload()[KEY_VALID], 0)
        c.on_situation(0.2, {"GPSGroundSpeed": 70.0, "AHRSRoll": 10.0, "AHRSPitch": 5.0})
        c.on_sample(Sample(0.2, 300.0, Q_OK))
        self.assertEqual(c.status_payload()[KEY_VALID], 1)

    def test_no_ahrs_is_unknown_attitude_not_a_bank(self):
        """Stratux sends AHRSRoll 3276.7 without an AHRS (seen in 20261206 logs)."""
        c = Core(load(None))
        c.on_situation(0.0, {"GPSGroundSpeed": 70.0, "AHRSRoll": 3276.7, "AHRSPitch": 3276.7})
        c.on_sample(Sample(0.0, 300.0, Q_OK))
        self.assertEqual(c.status_payload()[KEY_VALID], 1)

    def test_negative_gps_height_publishes_zero(self):
        c = Core(load(None))
        c.on_sample(Sample(0.0, -12.0, Q_OK))
        self.assertEqual(c.status_payload()[KEY_FT], 0)

    def test_everything_is_a_finite_integer(self):
        c = Core(load(None))
        c.on_sample(Sample(0.0, 123.456, Q_OK))
        for k, v in c.status_payload().items():
            self.assertIsInstance(v, int, k)


if __name__ == "__main__":
    unittest.main()
