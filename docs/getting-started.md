# Getting started

Steps 1 to 3 need only a computer; step 4 needs an RB-01, and step 5 the sensor.

## What you need

| Where | What |
|---|---|
| On a computer | Python 3.11+ with `python3-aiohttp` and `python3-websockets` (`sudo apt install python3-aiohttp python3-websockets`); node 18+ for the plate's tests; a roastbeef checkout next to this one for the HMI and the flight logs |
| On the RB-01 | the same Debian packages (`sudo make deps`), and roastbeef with the `EVENT_TYPE_RALT_*` alert rows and their voices (plan steps 1 and 2) |

## 1. Run it against the mock RB-01

Three terminals, from the repository root:

```bash
python3 tools/mock_bridge.py                                  # 1: a fake RB-01 on 127.0.0.1:8080
cd python && python3 -m rbradaraltimeter --bridge http://127.0.0.1:8080 --source sim --profile circuits   # 2
python3 tools/bridgectl.py watch ralt                         # 3: what the daemon publishes
```

Terminal 3 shows `raltft` falling through each approach of the circuit profile, faster below
200 ft. The mock records every callout:

```bash
curl http://127.0.0.1:8080/mock/alerts          # [{"Type": 32, "Title": "", "Tts": "", ...}, ...]
python3 tools/bridgectl.py cmd ping 42          # seq 1: rc 0 OK, ret 42
python3 tools/bridgectl.py cmd testcall 50      # rc 4 REFUSED: the sim is flying
python3 tools/bridgectl.py cmd source 1         # to gps_field: the mock's aircraft, parked
python3 tools/bridgectl.py cmd testcall 50      # 10 s later: rc 0, one callout in /mock/alerts
python3 tools/bridgectl.py set raltcallouts=0   # the height still moves, no more callouts
```

## 2. See the plate in the real HMI

```bash
python3 tools/mock_bridge.py --hmi ../roastbeef --add-ralt-rows
cd python && make run
```

Open `http://127.0.0.1:8080/RB-01/`, then ADDONS → radaraltimeter (flight) or radaraltimetersetup. `--add-ralt-rows` adds the
callout rows to roastbeef's `alertsMapping.json` if that checkout does not have them yet.

## 3. Replay real flights

```bash
python3 tools/replay_sqlite.py --rate 10 --patterns
```

Every flight log in `../roastbeef/test-data` goes through the real Core and callout engine, and
through the pattern estimator in node. What the numbers mean: [validation.md](validation.md).

## 4. Install on the RB-01

```bash
rsync -a --exclude .git ./ pi@192.168.10.1:rb-radar-altimeter/
ssh pi@192.168.10.1 'cd rb-radar-altimeter/python && sudo make deps install'
journalctl -u rb-radar-altimeter-py -f
```

The default source is `gps_field`: it works without the sensor, near a field of
`db.airfields.json`. On the ground, the setup page's TEST plays one callout: check it on the display and
in the headset. Packaging and OTA: [packaging.md](packaging.md).

## 5. Connect the radar altimeter

Edit `/boot/firmware/rb/rb-radar-altimeter.json`:

```json
"sensor": {
  "source": "radar",
  "radar": { "driver": "line", "device": "/dev/ttyUSB0", "baud": 115200,
             "unit": "m", "regex": "", "max_range_ft": 2500, "min_range_ft": 1, "offset_ft": 0.0 }
}
```

The `line` driver reads one ASCII reading per line: the first number of the line, or the first
group of `regex`, in `unit` (`m`, `ft`, `cm`). Look at what the sensor sends first:

```bash
stty -F /dev/ttyUSB0 115200 raw && cat /dev/ttyUSB0
```

A sensor with a binary protocol needs its own `Driver` in `python/rbradaraltimeter/sources.py`
(`TODO(D1)`), with a test of its parser in `tests/test_sources.py`.

Then `sudo systemctl restart rb-radar-altimeter-py`, and on the ground, aircraft level and
stopped for 10 s: the setup page's ZERO stores the antenna's height above the wheels for this run. Copy
the value (`raltoffset`, in tenths of a foot) into `offset_ft` to keep it.
