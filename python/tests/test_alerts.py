import json
import os
import unittest

from rbradaraltimeter.alerts import RateLimit, alert_body, resolve_types, row_id
from rbradaraltimeter.callouts import FAIL, HEIGHT, MINIMUMS, Call
from rbradaraltimeter.config import DEFAULTS, load, speech_for

ROWS = ["EVENT_TYPE_UNKOWN_WARNING", "EVENT_TYPE_RALT_40", "EVENT_TYPE_OTHER", "EVENT_TYPE_RALT_10",
        "EVENT_TYPE_RALT_FAIL", "EVENT_TYPE_RALT_MINIMUMS"]
MAPPING = {"en-US": [{"Id": i, "Text": i} for i in ROWS],
           "it-IT": [{"Id": i, "Text": i} for i in reversed(ROWS)]}   # another order: ignored

ROASTBEEF = os.path.join(os.path.dirname(__file__), "..", "..", "..", "roastbeef", "web",
                         "settings", "alertsMapping.json")


class MappingTest(unittest.TestCase):
    def test_types_by_id_in_en_us(self):
        self.assertEqual(resolve_types(MAPPING), {"EVENT_TYPE_RALT_40": 1, "EVENT_TYPE_RALT_10": 3,
                                                  "EVENT_TYPE_RALT_FAIL": 4, "EVENT_TYPE_RALT_MINIMUMS": 5})

    def test_garbage_mapping(self):
        self.assertEqual(resolve_types(None), {})
        self.assertEqual(resolve_types({"en-US": "x"}), {})
        self.assertEqual(resolve_types({"en-US": [1, {"Id": 5}]}), {})

    def test_row_ids(self):
        self.assertEqual(row_id(Call(0, HEIGHT, 40)), "EVENT_TYPE_RALT_40")
        self.assertEqual(row_id(Call(0, MINIMUMS, 150)), "EVENT_TYPE_RALT_MINIMUMS")
        self.assertEqual(row_id(Call(0, FAIL, 0)), "EVENT_TYPE_RALT_FAIL")

    @unittest.skipUnless(os.path.isfile(ROASTBEEF), "no ../roastbeef checkout")
    def test_roastbeef_has_every_default_row(self):
        with open(ROASTBEEF, encoding="utf-8") as f:
            types = resolve_types(json.load(f))
        for h in DEFAULTS["callouts"]["heights_ft"]:
            self.assertIn(f"EVENT_TYPE_RALT_{h}", types)
        self.assertIn("EVENT_TYPE_RALT_FAIL", types)
        self.assertIn("EVENT_TYPE_RALT_MINIMUMS", types)


class BodyTest(unittest.TestCase):
    def setUp(self):
        self.types = resolve_types(MAPPING)
        self.cfg = load(None)["callouts"]

    def test_recorded_always_sends_an_empty_tts(self):
        body = alert_body(Call(0, HEIGHT, 40), self.types, self.cfg)
        self.assertEqual(body, {"Type": 1, "Title": "", "Tts": ""})
        self.assertIn("Tts", json.loads(json.dumps(body)))

    def test_missing_row_is_none(self):
        self.assertIsNone(alert_body(Call(0, HEIGHT, 50), self.types, self.cfg))

    def test_tts_only_where_asked_and_only_from_100_ft(self):
        cfg = dict(self.cfg, speech="tts", tts_text={"200": "two hundred", "40": "forty"})
        self.assertEqual(speech_for(cfg, 200), "two hundred")
        self.assertEqual(speech_for(cfg, 40), "", "TTS below 100 ft (D4)")
        self.assertEqual(speech_for(cfg, 100), "", "tts without a text")
        cfg = dict(self.cfg, speech_by_height={"200": "tts"})
        self.assertEqual(speech_for(cfg, 200), "two hundred")
        self.assertEqual(speech_for(cfg, 100), "")

    def test_fail_is_never_spoken_by_tts(self):
        cfg = dict(self.cfg, speech="tts")
        self.assertEqual(alert_body(Call(0, FAIL, 0), self.types, cfg)["Tts"], "")


class RateLimitTest(unittest.TestCase):
    def test_two_a_second(self):
        r = RateLimit(2)
        self.assertEqual([r.allow(t) for t in (0.0, 0.1, 0.2, 0.9, 1.05, 1.1, 1.2)],
                         [True, True, False, False, True, True, False])


if __name__ == "__main__":
    unittest.main()
