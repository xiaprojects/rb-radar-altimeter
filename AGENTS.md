# AGENTS.md

Guidance for coding agents and developers changing this repository. Users start at `README.md`.

## What this is

The RB-01 radar altimeter addon: a Python daemon (`python/rbradaraltimeter/`) implementing
`docs/RALT-IF-v1.0.md`, a plate (`web/`), and offline tools that replay RB-01 flight logs.
It was made from the RB-01 addon template (`../rb-addons-template`), Python flavour only.
The plan is `../roastbeef/docs/tech-debt/radar-altimeter.md`. Sibling repositories in `../`:
`roastbeef` (RB-01 itself: the bridge in `main/bridge.go` and `main/managementinterface.go`,
alerts in `main/alerts.go` and `web/settings/alertsMapping.json`, the flight logs in
`test-data/`).

## Commands

```bash
cd python && make check                  # compileall, version check, unittest, node tests
python3 tools/replay_sqlite.py --rate 10 --patterns     # the 35 recorded flights, about 1 min
python3 tools/mock_bridge.py [--hmi ../roastbeef --add-ralt-rows]
python3 tools/bridgectl.py cmd ping 42
ota/build_release.sh dist                # OTA package off the Pi
```

`make check` must pass before every commit. CI (`.github/workflows/ci.yml`) runs it on Python 3.11
and on Ubuntu's system packages, and builds the OTA package. A `vX.Y.Z` tag runs `release.yml`
(`docs/packaging.md`). Python 3.11+ with `python3-aiohttp` and `python3-websockets`; node 18+
for `tests/js/`.

## Rules

- **The interface document is the contract.** Changing a key, a code, a unit, a timing or a
  callout rule means changing `docs/RALT-IF-v1.0.md` (or writing v1.1 for an incompatible
  change), `protocol.py`, the plate and `tools/bridgectl.py`.
- **Core, Policy, CalloutEngine and the sim stay pure**: no I/O, no clock, no sleeping. Time is a
  parameter. Effects belong in `daemon`, `bridge`, `alerts`, `rb01` and the sources' I/O.
- **One event loop, no threads, no locks.** The serial port is read with `loop.add_reader`.
- **Everything posted is a finite number**, integers where exactness matters, within 2^24.
- **No new runtime dependencies** beyond Debian's `python3-aiohttp` and `python3-websockets`.
  Tests and tools use the standard library (and node for the JS).
- **Alert types are resolved by `Id`** (`EVENT_TYPE_RALT_*`) from `alertsMapping.json`, never
  hard-coded. Every `POST /alert` carries `Tts`, `""` for a recorded voice.
- **A callout is on time or not at all**: no retry, no queue, no late speaking of a crossing.
- **Measure, do not guess.** A change to the callout rules or to the pattern estimator's weights
  is checked with the replay, and `docs/validation.md` is updated with the new measured numbers.
  Do not tune the engine to hide a GPS limit (the 10 and 20 ft calls): it is a property of the
  source, not of the engine.
- **The pattern estimator stays a pure JS module** (`web/js/patternestimator.js`): no Angular, no
  DOM, the data clock. It runs in node for `tests/js/` and `tools/replay_patterns.js`.
- **No large files in git.** Flight logs stay in `../roastbeef/test-data`; fixtures are cut with
  `tools/cut_fixture.py` and kept around 100 KB.
- **`ota/build_release.sh` mirrors the Makefile `install` target**: change them together.
- **Docs describe what the code does.** A behaviour change updates the doc that states it.
- `tools/mock_bridge.py` must keep behaving like RB-01. If roastbeef changes, change the mock and
  `docs/bridge-float.md` together, citing the roastbeef source.

## Facts about RB-01 the design rests on

- `POST /bridge/float` decodes `map[string]float32`, all or nothing. A change broadcasts the whole
  map to every `/bridge/float/ws` client and logs each changed key to the flight log. The
  WebSocket sends nothing on connect, never reads, has no ping.
- `POST /alert` takes `{"Type", "Title", "Tts"}` and answers `{"Id"}`; 400 when `Type` is not a
  row. A missing `Tts` makes RB-01 speak the row's text late through rbvoice.
- The `EVENT_TYPE_RALT_*` rows are `Transient` (group `AUDIO_STATUS_AGL`): never in `/getAlerts`;
  the display silences them with `Display_Audio_Agl_Enabled`. `_FAIL` is an ordinary warning.
- `ws /situation` pushes the whole `mySituation` every 100 ms, `ws /status` every second. The
  Stratux "no attitude" value is 3276.7: treat |v| > 360 as unknown.
- `db.airfields.json`: `Ele` in **metres**, one runway `heading`, `length_ft`; `IT-*` idents are
  ULM strips. Served from `/opt/stratux/www/settings/`.
- The flight logs log `mySituation` at about 1 Hz and `status` every 30 s; open them read-only
  (`mode=ro&immutable=1`).
- The plate list is the `*.html` files in `www/RB-01/addons/`; the controller is
  `Capitalize(name) + "Ctrl"`; only `addons/js/<name>.js` is loaded by RB-01 itself.

## Decisions (plan section 2)

- D1 open: the sensor model is unknown. A generic serial line driver; `TODO(D1)` in `sources.py`.
- D2: heights 200 100 50 40 30 20 10.
- D3: the plate's RADAR and CALLOUTS toggles are not persisted.
- D4: recorded voices by default; `Tts` always sent.
- From the template: commands carry a sequence number (`raltseq`); a command found at connect is
  answered STALE, never executed; a keepalive counter (`raltalive`); integers in scaled units.
