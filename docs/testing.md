# Testing

Everything here runs on a computer, without a Pi, a network or the sensor, except the last
section. The replay of real flights needs a roastbeef checkout next to this one, with its
`test-data/` flight logs.

## Unit and integration tests

```bash
cd python && make check    # compile, version check, unittest, and node tests when node is installed
```

| Test | File | Checks |
|---|---|---|
| Callouts | `tests/test_callouts.py` | The plan's profile table (approach, fast and flared approaches, go-around, touch-and-go, low pass, take-off, jitter, dropout, bank on base, taxi, minimums), each rule alone, and two recorded flights: an aerobatic slow-down (no call) and an approach (every call) |
| Core | `tests/test_core.py` | Every command and result code (ZERO and TESTCALL on the ground only), setpoints, stale on connect, validity by bank and pitch, the 3276.7 "no AHRS" attitude, offset, status |
| Policy | `tests/test_publisher.py` | The height bands, deltas, piggyback, keepalive; the POST count of a landing |
| Sources | `tests/test_sources.py` | Airfields (`Ele` in metres), gps_field hysteresis and range, the grid, the line driver (units, regex, no target, garbage), the radar on a FIFO, the sim |
| Alerts | `tests/test_alerts.py` | Types resolved by `Id` (also against roastbeef's real `alertsMapping.json` when the checkout is there), `Tts` always present, rate limit, late calls dropped |
| End to end | `tests/test_integration.py` | The daemon against `tools/mock_bridge.py`: a gps_field approach raises the right alerts, SOURCE and TESTCALL, a 400 on an unknown type, stale commands, last words |
| Pattern estimator | `tests/js/test_patternestimator.js` (node ≥ 18) | Left and right circuits, a cruise overflight, the pilot's field, end and side (flips before a lock, against what is flown, ended by another lock), L1 and learned layers, the data clock, bad input, the legs, the 3° path height, a recorded approach |
| Plate geometry | `tests/js/test_plate.js` | The gauge scale (10 ft steps apart), callout tick states, the pointer's source, the ramp and deviation on the approach only, badges; the circuit drawing moving with side and end, the lit leg, everything inside the viewBox |

The recorded fixtures are small cuts of real flights (`python/tests/fixtures/`, about 110 KB),
made with `tools/cut_fixture.py`.

## The mock RB-01

`tools/mock_bridge.py` is a fake RB-01 with the float bridge's quirks
([bridge-float.md](bridge-float.md)), plus what this addon talks to:

| Endpoint | Mock |
|---|---|
| `POST /alert` | Answers `{"Id": n}`, or 400 when the `Type` is not a row, as RB-01. Recorded: `GET /mock/alerts` |
| `GET /settings/alertsMapping.json`, `db.airfields.json` | From `--hmi ROASTBEEF`, else a built-in mapping with the RALT rows and one parked airfield |
| `ws /situation` | A parked aircraft at 10 Hz, its fix time stamped on every frame |
| `ws /status` | Every second |

```bash
python3 tools/mock_bridge.py                                  # http://127.0.0.1:8080
python3 tools/mock_bridge.py --hmi ../roastbeef --add-ralt-rows   # + the RB-01 HMI with the plate
cd python && make run                                         # the daemon against it
python3 -m rbradaraltimeter --bridge http://127.0.0.1:8080 --source sim --profile circuits
curl http://127.0.0.1:8080/mock/alerts                        # the callouts raised
```

`--add-ralt-rows` adds the `EVENT_TYPE_RALT_*` rows to a roastbeef mapping that does not have
them yet.

## bridgectl

```bash
python3 tools/bridgectl.py watch ralt
python3 tools/bridgectl.py cmd ping 42
python3 tools/bridgectl.py cmd testcall 50        # REFUSED unless stopped for 10 s
python3 tools/bridgectl.py cmd source 3           # to the sim
python3 tools/bridgectl.py --url http://192.168.10.1 cmd zero
```

Exit code of `cmd`: 0 OK, 1 an error result code, 2 no response.

## Replaying real flights

```bash
python3 tools/replay_sqlite.py                    # every flight in ../roastbeef/test-data, 1 Hz
python3 tools/replay_sqlite.py --rate 10 --patterns   # + interpolated to 10 Hz, + the pattern estimator
python3 tools/replay_sqlite.py --flight 20261206 -v   # one flight, every call
python3 tools/replay_sqlite.py --set validity.max_bank_deg=60
```

It opens the flight logs read-only, feeds every `mySituation` row through the real `Core`,
sources and callout engine (gps_field and gps_grid), and reports per flight: landings found,
the callouts of each landing, callouts outside a landing, and the dropouts (a valid height lost
below 300 ft). With `--patterns` it exports the flights and runs
`node tools/replay_patterns.js`. The measured results and what they mean are in
[validation.md](validation.md).

## On the RB-01

```bash
journalctl -u rb-radar-altimeter-py -f                       # the daemon, every alert with its latency
python3 tools/bridgectl.py --url http://192.168.10.1 watch ralt
```

In the HMI: ADDONS → radaraltimetersetup. On the ground, TEST VOICE → TEST plays one callout through
the display and the headset. `systemctl stop rb-radar-altimeter-py`: the status turns STOPPED at
once; `kill -9` instead and it turns NO DATA after 15 s.
