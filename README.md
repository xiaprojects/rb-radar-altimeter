# rb-radar-altimeter

An **RB-01** addon for a radar altimeter: the height above ground on the display, height
callouts ("two hundred", "one hundred", "fifty" ... "ten") through RB-01's alert voices, and a
traffic pattern view that works out which field, which runway end and which circuit the pilot is
flying, with no autopilot destination.

It is advisory. The callouts and the circuit never replace the look outside.

- **A daemon** (`python/rbradaraltimeter/`) reads the height from one source and publishes it on
  RB-01's float bridge ([RALT-IF v1.0](docs/RALT-IF-v1.0.md)). Its callout engine arms above
  300 ft and calls each height once per approach, only descending, with a valid height, and
  never in cruise, aerobatics or taxi. Each callout is a `POST /alert` with the row's recorded
  voice.
- **Four sources**: `radar` (a serial radar altimeter: a generic ASCII line driver until the
  sensor model is known), `gps_field` (GPS altitude above the nearest field's elevation),
  `gps_grid` (above RB-01's terrain grid) and `sim`. The GPS sources work without the sensor,
  for testing; they are not a radar altimeter ([validation](docs/validation.md)).
- **Two plates** (`web/`), for the 480 round panel and the 1024 × 600 one, driven with the
  knob: `radaraltimeter`, the circuit beside a glide gauge (height, the 3° path, the callout
  heights), with LH/RH, runway and field buttons that are always the pilot's choice; and
  `radaraltimetersetup`, the settings. The pattern estimator is a pure JS module
  ([pattern-estimator.md](docs/pattern-estimator.md)).

Built from the RB-01 addon template, Python only. The plan is roastbeef
`docs/tech-debt/radar-altimeter.md`.

## Quick start (no RB-01 needed)

```bash
sudo apt install python3-aiohttp python3-websockets
python3 tools/mock_bridge.py                     # terminal 1: a fake RB-01 on :8080
cd python && python3 -m rbradaraltimeter --bridge http://127.0.0.1:8080 --source sim --profile circuits
python3 tools/bridgectl.py watch ralt            # terminal 3: the height
curl http://127.0.0.1:8080/mock/alerts           # the callouts raised
```

With a roastbeef checkout next to this one, `python3 tools/mock_bridge.py --hmi ../roastbeef
--add-ralt-rows` also serves the RB-01 display with the plate in it, at
`http://127.0.0.1:8080/RB-01/`. More in [getting started](docs/getting-started.md).

Against a development RB-01 on another host or port, from the checkout:

```bash
cd python && python3 -m rbradaraltimeter --config ../config/rb-radar-altimeter.json --bridge http://127.0.0.1:8123
```

## What is inside

```
config/rb-radar-altimeter.json   every setting, with its default (installed to /boot/firmware/rb/)
config/patterns.example.json     the format of a field's circuit file (L1)
python/                          the daemon, tests, Makefile, systemd unit
web/                             the plates: radaraltimeter.*, radaraltimetersetup.*, js/patternestimator.js
tests/js/                        node tests of the pattern estimator and the plate's geometry
tools/mock_bridge.py             a fake RB-01: bridge, /alert, settings, /situation, /status (and the HMI)
tools/bridgectl.py               drive the addon from the shell, as the plate does
tools/replay_sqlite.py           replay RB-01 flight logs through the real daemon code
tools/replay_patterns.js         replay them through the pattern estimator; --tune
tools/learn_patterns.py          learn circuits from flight logs: patterns.learned.json (L2, L3)
tools/flightdata.py, cut_fixture.py   flight log reading, test fixtures
ota/                             version file, OTA package scripts
docs/                            everything below
```

## Documentation

| Read | To |
|---|---|
| [Getting started](docs/getting-started.md) | run it, see the plate, replay flights, install, connect the sensor |
| [RALT-IF v1.0](docs/RALT-IF-v1.0.md) | the contract: keys, commands, callout rules, alerts, configuration |
| [Validation](docs/validation.md) | what the replay of 35 real flights measured, and the GPS limits |
| [Pattern estimator](docs/pattern-estimator.md) | field, runway end, side and leg; `patterns.json` |
| [Architecture](docs/architecture.md) | the parts of the daemon and the rules they keep |
| [The plates](docs/web-plate.md) | the flight page, the setup page, the knob, the style |
| [Testing](docs/testing.md) | tests, the mock, bridgectl, the replay |
| [Packaging](docs/packaging.md) | install, systemd, configuration, OTA, releases |

Background from the template: [how addons work](docs/how-addons-work.md),
[the float bridge](docs/bridge-float.md), [command-response](docs/command-response.md),
[data optimisation](docs/data-optimisation.md).

## Status

0.1.0, not released. `make check` passes (Python unit and integration tests, node tests). The
replay of 35 recorded flights finds every landing's callouts down to the GPS limit and no callout
in cruise, aerobatics or taxi. **Not yet run** on an RB-01, with the radar sensor (model unknown),
or on the physical displays (screenshots in the HMI only).

## License

AGPL-3.0, like RB-01 (roastbeef). The addon talks to RB-01 over HTTP only.
