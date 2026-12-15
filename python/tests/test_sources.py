import os
import unittest

from rbradaraltimeter.config import DEFAULTS
from rbradaraltimeter.sources import (
    M_TO_FT, NM_M, Q_FAULT, Q_NO_SENSOR, Q_OK, Q_OUT_OF_RANGE, Airfields, GpsFieldSource,
    GpsGridSource, LineDriver, RadarSource, SimSource, distance_m, make_driver,
)

# Two strips 2 NM apart on one meridian, Ele in METRES as in db.airfields.json.
FIELDS = [
    {"ident": "AAAA", "Lat": 45.0, "Lon": 10.0, "Ele": 100.0},
    {"ident": "BBBB", "Lat": 45.0 + 2 * NM_M / 111195, "Lon": 10.0, "Ele": 150.0},
    {"ident": "NOELE", "Lat": 45.01, "Lon": 10.0},
]


def frame(lat, lon, alt_ft, fix=1.0, quality=1):
    return {"GPSLastFixSinceMidnightUTC": fix, "GPSLatitude": lat, "GPSLongitude": lon,
            "GPSAltitudeMSL": alt_ft, "GPSFixQuality": quality}


class AirfieldsTest(unittest.TestCase):
    def test_elevation_is_metres_and_rows_without_it_are_left_out(self):
        a = Airfields(FIELDS)
        self.assertEqual(len(a), 2)
        d, row = a.nearest(45.0, 10.0, 1000)
        self.assertEqual(row[0], "AAAA")
        self.assertAlmostEqual(row[3], 100.0 * M_TO_FT)

    def test_distance(self):
        self.assertAlmostEqual(distance_m(45, 10, 45 + 1 / 60, 10) / NM_M, 1.0, places=2)

    def test_garbage(self):
        self.assertEqual(len(Airfields("x")), 0)
        self.assertEqual(len(Airfields([1, None, {"Lat": "a"}])), 0)


class GpsFieldTest(unittest.TestCase):
    def setUp(self):
        self.src = GpsFieldSource(DEFAULTS["sensor"]["gps_field"], Airfields(FIELDS))

    def test_height_above_the_nearest_field(self):
        s = self.src.compute(0.0, frame(45.0, 10.0, 100 * M_TO_FT + 250))
        self.assertEqual((s.quality, s.ref), (Q_OK, "AAAA"))
        self.assertAlmostEqual(s.height_ft, 250)

    def test_a_repeated_fix_is_not_a_new_sample(self):
        self.assertIsNotNone(self.src.compute(0.0, frame(45.0, 10.0, 500, fix=5.0)))
        self.assertIsNone(self.src.compute(0.1, frame(45.0, 10.0, 500, fix=5.0)))
        self.assertIsNotNone(self.src.compute(0.2, frame(45.0, 10.0, 500, fix=5.1)))

    def test_beyond_3_nm_is_out_of_range(self):
        s = self.src.compute(0.0, frame(45.2, 10.0, 3000))
        self.assertEqual((s.quality, s.height_ft), (Q_OUT_OF_RANGE, None))

    def test_no_fix_is_a_fault_and_no_fields_no_sensor(self):
        self.assertEqual(self.src.compute(0.0, frame(45.0, 10.0, 500, quality=0)).quality, Q_FAULT)
        empty = GpsFieldSource(DEFAULTS["sensor"]["gps_field"], None)
        self.assertEqual(empty.compute(0.0, frame(45.0, 10.0, 500)).quality, Q_NO_SENSOR)

    def test_the_field_is_kept_until_another_is_clearly_nearer(self):
        mid = 45.0 + NM_M / 111195          # halfway, 1 NM from each
        self.assertEqual(self.src.compute(0, frame(45.0, 10.0, 1000, 1)).ref, "AAAA")
        self.assertEqual(self.src.compute(1, frame(mid + 0.001, 10.0, 1000, 2)).ref, "AAAA")
        far = 45.0 + 1.3 * NM_M / 111195    # 1.3 NM from A, 0.7 from B: past the margin
        self.assertEqual(self.src.compute(2, frame(far, 10.0, 1000, 3)).ref, "BBBB")

    def test_read_returns_each_new_sample_once(self):
        self.src.on_situation(0.0, frame(45.0, 10.0, 500, fix=1))
        self.src.on_situation(0.1, frame(45.0, 10.0, 500, fix=1))
        self.src.on_situation(0.2, frame(45.0, 10.0, 510, fix=2))
        self.assertEqual(len(self.src.read(0.3)), 2)
        self.assertEqual(self.src.read(0.4), [])


class GpsGridTest(unittest.TestCase):
    def test_agl_while_valid(self):
        g = GpsGridSource()
        g.on_status(0.0, {"Terrain_AglFt": 420, "Terrain_AglValid": True})
        g.on_status(1.0, {"Terrain_AglFt": 0, "Terrain_AglValid": False})
        g.on_status(2.0, {"Uptime": 5})                    # an RB-01 without terrain fields
        got = g.read(2.0)
        self.assertEqual([(s.height_ft, s.quality) for s in got], [(420.0, Q_OK), (None, Q_OUT_OF_RANGE)])


class LineDriverTest(unittest.TestCase):
    def test_units(self):
        self.assertAlmostEqual(LineDriver("m").feed(b"10\n")[0], 10 * M_TO_FT)
        self.assertAlmostEqual(LineDriver("cm").feed(b"1000\r\n")[0], 10 * M_TO_FT)
        self.assertEqual(LineDriver("ft").feed(b"42.5\n"), [42.5])

    def test_split_reads_and_bad_lines(self):
        d = LineDriver("ft")
        self.assertEqual(d.feed(b"12."), [])
        self.assertEqual(d.feed(b"5\nhello\n\n13\n"), [12.5, 13.0])
        self.assertEqual(d.bad_lines, 1)

    def test_no_target(self):
        self.assertEqual(LineDriver("m").feed(b"inf\n---\nnan\n"), [None, None, None])

    def test_regex(self):
        d = LineDriver("m", r"D=([-0-9.]+)")
        self.assertAlmostEqual(d.feed(b"T=21.0 D=3.5 Q=9\n")[0], 3.5 * M_TO_FT)
        self.assertEqual(d.feed(b"T=21.0 Q=9\n"), [])

    def test_garbage_without_newline_is_dropped(self):
        d = LineDriver("m")
        d.feed(b"x" * 500)
        self.assertEqual(d.feed(b"5\n"), [5 * M_TO_FT])

    def test_make_driver(self):
        self.assertIsInstance(make_driver(DEFAULTS["sensor"]["radar"]), LineDriver)
        with self.assertRaises(ValueError):
            make_driver({**DEFAULTS["sensor"]["radar"], "driver": "nope"})


class RadarTest(unittest.TestCase):
    def test_range_and_clamp(self):
        r = RadarSource(DEFAULTS["sensor"]["radar"], 0.5)
        r.feed(0.0, b"0.1\n100\n9999\n")             # metres: 0.33 ft, 328 ft, beyond 2500 ft
        got = r.read(0.0)
        self.assertEqual([s.quality for s in got], [Q_OK, Q_OK, Q_OUT_OF_RANGE])
        self.assertEqual(got[0].height_ft, 1)         # clamped to min_range_ft
        self.assertAlmostEqual(got[1].height_ft, 100 * M_TO_FT)

    def test_a_missing_device_is_no_sensor(self):
        cfg = {**DEFAULTS["sensor"]["radar"], "device": "/nonexistent/ttyRADAR"}
        r = RadarSource(cfg, 0.5)
        r._open(0.0)
        self.assertEqual([s.quality for s in r.read(0.0)], [Q_NO_SENSOR])

    def test_reads_a_pipe(self):
        """A FIFO stands in for the serial device: the loop's add_reader path."""
        import asyncio
        import tempfile
        d = tempfile.mkdtemp()
        path = os.path.join(d, "radar")
        os.mkfifo(path)

        async def run():
            r = RadarSource({**DEFAULTS["sensor"]["radar"], "device": path, "unit": "ft"}, 0.5,
                            clock=lambda: 1.0)
            loop = asyncio.get_running_loop()
            r.start(loop)
            w = os.open(path, os.O_WRONLY)
            os.write(w, b"42\n43\n")
            got = []
            for _ in range(100):
                got += r.read(1.0)
                if len(got) >= 2:
                    break
                await asyncio.sleep(0.01)
            os.close(w)
            r.close()
            return got

        got = asyncio.run(run())
        os.unlink(path)
        os.rmdir(d)
        self.assertEqual([s.height_ft for s in got], [42.0, 43.0])


class SimTest(unittest.TestCase):
    def test_sim_brings_flight_state(self):
        s = SimSource(0.0, "approach", noise_ft=0).read(1.0)[0]
        self.assertEqual((s.quality, s.height_ft, s.gs), (Q_OK, 600.0, 70.0))


if __name__ == "__main__":
    unittest.main()
