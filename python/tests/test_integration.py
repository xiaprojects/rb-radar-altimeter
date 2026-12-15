"""The daemon against tools/mock_bridge.py, which behaves like RB-01's bridge,
alert API, /situation and /status."""

import asyncio
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tools"))

try:
    import aiohttp  # noqa: F401
    import websockets  # noqa: F401
    from aiohttp import web
    from mock_bridge import BUILTIN_MAPPING, MockBridge, add_ralt_rows, decode_float_map, f32_json
except ImportError as e:  # pragma: no cover
    raise unittest.SkipTest(f"needs python3-aiohttp and python3-websockets: {e}")

from rbradaraltimeter import core as core_module
from rbradaraltimeter.config import load, set_bridge_base
from rbradaraltimeter.daemon import Daemon
from rbradaraltimeter.protocol import (
    CMD_PING, CMD_SOURCE, CMD_TESTCALL, CMD_ZERO, KEY_ACK, KEY_ALIVE, KEY_ARG, KEY_CMD, KEY_ENABLE,
    KEY_ENABLE_ACTIVE, KEY_RC, KEY_RET, KEY_SEQ, KEY_SOURCE, KEY_STATUS, KEY_VALID, RC_OK,
    RC_STALE, SOURCE_SIM, STATUS_OUT_OF_RANGE, STATUS_RUNNING, STATUS_STOPPED,
)
from rbradaraltimeter.sources import M_TO_FT

FIELD = {"ident": "TEST", "Lat": 45.0, "Lon": 10.0, "Ele": 100.0}   # Ele in metres
ELE_FT = 100.0 * M_TO_FT


class MockBridgeTest(unittest.TestCase):
    def test_drops_a_whole_post_for_one_non_number(self):
        self.assertIsNone(decode_float_map(b'{"a": 1, "b": "x"}'))
        self.assertIsNone(decode_float_map(b'{"a": 1, "b": null}'))
        self.assertIsNone(decode_float_map(b'{"a": true}'))
        self.assertEqual(decode_float_map(b'{"a": 1, "b": 2.5}'), {"a": 1.0, "b": 2.5})

    def test_values_are_float32(self):
        v = decode_float_map(b'{"a": 0.1}')["a"]
        self.assertNotEqual(v, 0.1)
        self.assertEqual(f32_json(v), 0.1)
        self.assertEqual(decode_float_map(b'{"a": 16777217}')["a"], 16777216)

    def test_ralt_rows_are_appended_once(self):
        m = add_ralt_rows(add_ralt_rows(BUILTIN_MAPPING))
        ids = [r["Id"] for r in m["en-US"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("EVENT_TYPE_RALT_10", ids)


class DaemonTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mock = MockBridge(mapping=add_ralt_rows(BUILTIN_MAPPING), airfields=[FIELD])
        self.runner = web.AppRunner(self.mock.app())
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        self.cfg = load(None)
        set_bridge_base(self.cfg, f"http://127.0.0.1:{self.port}")
        self.cfg["sensor"]["period_s"] = 0.02
        self.stop = asyncio.Event()
        self.task = None
        self.daemon = None
        self.fix = 0.0

    async def asyncTearDown(self):
        self.stop.set()
        if self.task:
            await asyncio.wait_for(self.task, 5)
        await self.runner.cleanup()

    def start(self):
        self.daemon = Daemon(self.cfg)
        self.task = asyncio.create_task(self.daemon.run(self.stop))

    async def wait_for(self, what, cond, tries=500):
        for _ in range(tries):
            if cond():
                return
            await asyncio.sleep(0.01)
        self.fail(f"timed out waiting for {what}; bridge holds {json.loads(self.mock.snapshot())}")

    async def command(self, code, arg, seq):
        await self.mock.set_values({KEY_CMD: code, KEY_ARG: arg, KEY_SEQ: seq})
        await self.wait_for(f"the response to {seq}", lambda: self.mock.values.get(KEY_ACK) == seq)
        return round(self.mock.values[KEY_RC]), self.mock.values[KEY_RET]

    def fly(self, h_ft, gs=70.0):
        self.fix += 0.1
        self.mock.situation = {"GPSLastFixSinceMidnightUTC": self.fix, "GPSFixQuality": 1,
                               "GPSLatitude": 45.0, "GPSLongitude": 10.0,
                               "GPSAltitudeMSL": ELE_FT + h_ft, "GPSGroundSpeed": gs,
                               "AHRSRoll": 0.0, "AHRSPitch": -3.0}

    async def test_publishes_and_answers(self):
        self.start()
        await self.wait_for("the first status", lambda: KEY_STATUS in self.mock.values)
        # 1, or 2 when the bridge link came up after the first post: link up forces a full post
        self.assertGreaterEqual(self.mock.values[KEY_ALIVE], 1)
        await self.wait_for("the daemon's first read", lambda: self.mock.clients and self.mock.stats["gets"])
        self.assertEqual(await self.command(CMD_PING, 1234, 1), (RC_OK, 1234))
        await self.mock.set_values({KEY_ENABLE: 0})
        await self.wait_for("the stop", lambda: self.mock.values.get(KEY_STATUS) == STATUS_STOPPED)
        self.assertEqual(self.mock.values[KEY_ENABLE_ACTIVE], 0)

    async def test_reports_a_stale_command(self):
        await self.mock.set_values({KEY_CMD: CMD_ZERO, KEY_SEQ: 41})
        self.start()
        await self.wait_for("the stale response", lambda: self.mock.values.get(KEY_ACK) == 41)
        self.assertEqual(self.mock.values[KEY_RC], RC_STALE)

    async def test_gps_field_approach_raises_the_calls(self):
        """The whole chain: /situation -> gps_field -> Core -> POST /alert."""
        c = self.cfg["callouts"]
        c.update(heights_ft=[200, 100, 50], arm_above_ft=250, arm_for_s=0.3, max_per_s=10)
        self.fly(1000)
        self.start()
        await self.wait_for("the mapping", lambda: self.daemon.pusher.types)
        await self.wait_for("the airfields", lambda: self.daemon.airfields is not None)
        await self.wait_for("a valid height", lambda: self.mock.values.get(KEY_VALID) == 1)
        self.assertEqual(self.mock.values[KEY_STATUS], STATUS_RUNNING)
        h = 300.0
        while h > -5:
            self.fly(h)
            await asyncio.sleep(0.1)
            if h > 260 and self.daemon.core.engine.highest_armed() == 0:
                continue                              # level until armed
            h -= 5.0                                  # 3000 fpm
        await self.wait_for("three alerts", lambda: len(self.mock.alerts) >= 3)
        got = [(a["Id"], a["Title"], a["Tts"]) for a in self.mock.alerts]
        self.assertEqual(got, [("EVENT_TYPE_RALT_200", "", ""), ("EVENT_TYPE_RALT_100", "", ""),
                               ("EVENT_TYPE_RALT_50", "", "")])
        types = {r["Id"]: i for i, r in enumerate(self.mock.mapping["en-US"])}
        self.assertEqual(self.mock.alerts[0]["Type"], types["EVENT_TYPE_RALT_200"])

    async def test_far_from_any_field_is_out_of_range(self):
        self.mock.situation = {**self.mock.situation, "GPSLatitude": 46.0, "GPSLongitude": 10.0,
                               "GPSLastFixSinceMidnightUTC": 1.0, "GPSGroundSpeed": 100.0}
        self.start()
        await self.wait_for("out of range", lambda: self.mock.values.get(KEY_STATUS) == STATUS_OUT_OF_RANGE)
        self.assertEqual(self.mock.values[KEY_VALID], 0)

    async def test_source_command_and_testcall(self):
        core_module.ON_GROUND_S, saved = 0.3, core_module.ON_GROUND_S
        try:
            self.start()
            await self.wait_for("the daemon's first read", lambda: self.mock.clients and self.mock.stats["gets"])
            self.assertEqual(await self.command(CMD_SOURCE, SOURCE_SIM, 1), (RC_OK, SOURCE_SIM))
            await self.wait_for("the sim source", lambda: self.mock.values.get(KEY_SOURCE) == SOURCE_SIM)
            # Back on gps_field, parked: the mock's default situation is GS 0.
            self.assertEqual(await self.command(CMD_SOURCE, 1, 2), (RC_OK, 1))
            await self.wait_for("the mapping", lambda: self.daemon.pusher.types)
            await asyncio.sleep(0.5)
            self.assertEqual(await self.command(CMD_TESTCALL, 40, 3), (RC_OK, 40))
            await self.wait_for("the test call", lambda: self.mock.alerts)
            self.assertEqual((self.mock.alerts[0]["Id"], self.mock.alerts[0]["Tts"]), ("EVENT_TYPE_RALT_40", ""))
        finally:
            core_module.ON_GROUND_S = saved

    async def test_an_unknown_type_is_refused_like_rb01(self):
        async with aiohttp.ClientSession() as s:
            async with s.post(f"http://127.0.0.1:{self.port}/alert", data=json.dumps({"Type": 999})) as r:
                self.assertEqual(r.status, 400)
            async with s.post(f"http://127.0.0.1:{self.port}/alert", data=json.dumps({"Type": 0, "Tts": ""})) as r:
                self.assertEqual((r.status, (await r.json())["Id"]), (200, 1))

    async def test_last_words_on_stop(self):
        self.start()
        await self.wait_for("the first status", lambda: KEY_STATUS in self.mock.values)
        self.stop.set()
        await asyncio.wait_for(self.task, 5)
        self.task = None
        self.assertEqual(self.mock.values[KEY_STATUS], STATUS_STOPPED)


if __name__ == "__main__":
    unittest.main()
