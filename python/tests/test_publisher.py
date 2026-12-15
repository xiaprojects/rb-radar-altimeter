import asyncio
import unittest

from rbradaraltimeter.config import DEFAULTS
from rbradaraltimeter.core import response
from rbradaraltimeter.protocol import (
    KEY_ACK, KEY_ALIVE, KEY_ARMED, KEY_CALLOUTS_ACTIVE, KEY_ENABLE_ACTIVE, KEY_FT, KEY_LAST,
    KEY_OFFSET, KEY_SOURCE, KEY_STATUS, KEY_VALID, KEY_VS, RC_OK, SEQ_MAX, STATUS_KEYS,
)
from rbradaraltimeter.publisher import KEEPALIVE, METER, STATE, Policy, Sender

CFG = DEFAULTS["publish"]


def status(ft=0, valid=1, vs=0, st=1, **kw):
    s = {KEY_STATUS: st, KEY_SOURCE: 1, KEY_FT: ft, KEY_VALID: valid, KEY_VS: vs, KEY_ARMED: 0,
         KEY_LAST: 0, KEY_ENABLE_ACTIVE: 1, KEY_CALLOUTS_ACTIVE: 1, KEY_OFFSET: 0}
    s.update(kw)
    return s


class PolicyTest(unittest.TestCase):
    def setUp(self):
        self.p = Policy(CFG)
        self.first = self.p.decide(status(1500), 0.0)

    def test_first_payload_is_full_with_alive(self):
        got, reason = self.first
        self.assertEqual(reason, KEEPALIVE)
        self.assertEqual(got, {**status(1500), KEY_ALIVE: 1})
        self.assertEqual(set(got), set(STATUS_KEYS) | {KEY_ALIVE})

    def test_nothing_changed_nothing_sent(self):
        self.assertEqual(self.p.decide(status(1500), 1.0), (None, None))

    def test_state_goes_at_once_and_alone(self):
        self.assertEqual(self.p.decide(status(1500, st=4), 0.1), ({KEY_STATUS: 4}, STATE))

    def test_cruise_band_50_ft_every_2_s(self):
        self.assertEqual(self.p.decide(status(1540), 2.0), (None, None))
        self.assertEqual(self.p.decide(status(1550), 2.0), ({KEY_FT: 1550}, METER))
        self.assertEqual(self.p.decide(status(1650), 3.0), (None, None))   # within 2 s
        self.assertEqual(self.p.decide(status(1650), 4.0)[0], {KEY_FT: 1650})

    def test_middle_band_10_ft_every_half_second(self):
        p = Policy(CFG)
        p.decide(status(500), 0.0)
        self.assertEqual(p.decide(status(491), 0.5), (None, None))
        self.assertEqual(p.decide(status(490), 0.5)[0], {KEY_FT: 490})
        self.assertEqual(p.decide(status(470), 0.8), (None, None))
        self.assertEqual(p.decide(status(470), 1.0)[0], {KEY_FT: 470})

    def test_low_band_1_ft_every_200_ms(self):
        p = Policy(CFG)
        p.decide(status(150), 0.0)
        self.assertEqual(p.decide(status(149), 0.2)[0], {KEY_FT: 149})
        self.assertEqual(p.decide(status(148), 0.3), (None, None))
        self.assertEqual(p.decide(status(148), 0.4)[0], {KEY_FT: 148})

    def test_a_landing_is_about_150_posts(self):
        """600 ft to 0 at 500 fpm, 20 Hz: the plan's estimate (RALT-IF, publish policy)."""
        p = Policy(CFG)
        posts, t, h = 0, 0.0, 600.0
        p.decide(status(600), 0.0)
        while h > 0:
            t += 0.05
            h -= 500 / 60 * 0.05
            got, reason = p.decide(status(round(h), vs=-500), t)
            posts += got is not None and reason != KEEPALIVE
        self.assertTrue(100 <= posts <= 200, posts)

    def test_invalid_goes_at_once_with_zero(self):
        self.assertEqual(self.p.decide(status(0, valid=0), 0.1)[0], {KEY_VALID: 0, KEY_FT: 0})

    def test_vs_deadband(self):
        p = Policy(CFG)
        p.decide(status(150, vs=-500), 0.0)
        self.assertEqual(p.decide(status(150, vs=-540), 0.5), (None, None))
        self.assertEqual(p.decide(status(150, vs=-560), 0.6)[0], {KEY_VS: -560})

    def test_response_carries_changed_status(self):
        got = self.p.with_response(status(1500, **{KEY_LAST: 40}), response(3, RC_OK, 1), 0.1)
        self.assertEqual(got, {**response(3, RC_OK, 1), KEY_LAST: 40})
        self.assertEqual(self.p.decide(status(1500, **{KEY_LAST: 40}), 0.2), (None, None))

    def test_keepalive_repeats_everything_and_counts_alive(self):
        got, reason = self.p.decide(status(1500), 5.0)
        self.assertEqual((reason, got[KEY_ALIVE], len(got)), (KEEPALIVE, 2, len(STATUS_KEYS) + 1))

    def test_alive_wraps(self):
        p = Policy(CFG)
        p.alive = SEQ_MAX
        self.assertEqual(p.decide(status(0), 0.0)[0][KEY_ALIVE], 1)

    def test_force_full(self):
        self.p.force_full()
        self.assertEqual(self.p.decide(status(1500), 0.1)[1], KEEPALIVE)


class SenderTest(unittest.IsolatedAsyncioTestCase):
    async def test_retries_under_newer_values(self):
        posted, failed = [], []
        first = asyncio.Event()

        async def post(payload):
            if not first.is_set():
                first.set()
                raise ConnectionError("down")
            posted.append(payload)

        s = Sender(post, failed=lambda: failed.append(1))
        task = asyncio.create_task(s.run())
        s.put({KEY_ACK: 1, KEY_FT: 100})
        await first.wait()
        s.put({KEY_FT: 110})
        for _ in range(300):
            if posted:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        self.assertEqual(posted, [{KEY_ACK: 1, KEY_FT: 110}])
        self.assertEqual(failed, [1])


if __name__ == "__main__":
    unittest.main()
