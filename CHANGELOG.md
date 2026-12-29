# Changelog

## Unreleased

- The flight plate redesigned after the bench test: one page, no tabs, the circuit (north up,
  larger, the current leg lit, no leg names) beside a vertical glide gauge (height above the
  field on a stretched scale, the 3° path in magenta, the aircraft as a moving pointer, RA or
  GPS, the deviation, the callout heights as ticks). The big height text and the bullets are
  gone; status is a small badge.
- LH/RH, ⇄ RWY and FIELD always work: the pilot's side and end are kept per field in the
  estimator (`flipSide`, `flipEnd`, `setPilotSide`), win over everything, and redraw at once.
  Before, the end flip only applied to a locked field and there was no side flip.
- The settings moved to their own plate, `radaraltimetersetup`.
- `tests/js/test_plate.js`: the gauge and circuit geometry.
- An AP button on the flight plate: RB-01's autopilot around the circuit to the runway shown
  (base, final, threshold) on a 3° path down to the threshold, over `/autopilot`. Off until
  tapped; it follows LH/RH, ⇄ RWY and FIELD while engaged, never the estimator alone, and shows
  the runway in force. No terrain protection. `mock_bridge.py` answers
  `/autopilot`.
- A synthetic PAPI, an overlay centred at the top of the flight plate: four lights, white above
  the path and red below, from the aircraft's height over its distance to the threshold. Shown
  on FINAL and SHORT FINAL at a locked field with a height only, labelled `SYNTH PAPI`. The
  path angle is 3° unless `papi_deg` in `patterns.json` sets the field's (or one end's); the
  glide ramp follows the same angle (`estimate().pathDeg`).

## 0.1.0 (not released)

First version of the radar altimeter addon, from the RB-01 addon template (Python only).

- RALT-IF v1.0: height above ground (`raltft`, `raltvalid`, `raltvs`), status and source,
  callout state (`raltarmed`, `raltlast`), setpoints `raltenable` and `raltcallouts`, commands
  PING, ZERO (installation offset, on the ground only), TESTCALL (on the ground only) and SOURCE.
  Publish policy with a deadband and period by height: 50 ft / 2 s in cruise, 1 ft / 0.2 s
  below 200 ft.
- Sources: `radar` (serial, generic ASCII line driver; the sensor model is still open),
  `gps_field` (above the nearest field's elevation), `gps_grid` (above RB-01's terrain grid),
  `sim` (flight profiles). Validity by freshness, range, bank (30°) and pitch (20°); an unknown
  attitude (3276.7) is not held against the height.
- Callout engine: heights 200 100 50 40 30 20 10 and optional minimums, armed above 300 ft,
  called once per approach when descending, re-armed by a go-around or a bounce, FAIL once per
  approach on a sensor fault.
- Alerts through `POST /alert`, types resolved by `Id` from `alertsMapping.json`, `Tts` always
  sent (`""` for the recorded voices), 0.3 s timeout, no retry, at most 2 a second.
- The plate `radaraltimeter`: PATTERN, HEIGHT and SETUP views for the round 480 panel and
  1024 × 600, knob navigation, VOICE ON DISPLAY (`Display_Audio_Agl_Enabled`).
- The pattern estimator `web/js/patternestimator.js`: field, runway end, circuit side and
  height, leg of the own aircraft and of traffic, from the flight alone; tuned on 35 recorded
  flights. `patterns.json` (L1) and `patterns.learned.json` (L2, L3) formats.
- Tools: `replay_sqlite.py` and `replay_patterns.js` (replay and measure recorded flights),
  `learn_patterns.py`, `cut_fixture.py`; `mock_bridge.py` mocks `POST /alert`, the settings
  files, `/situation` and `/status`.
- `docs/validation.md`: the measured callouts and pattern estimates on 35 flights, with the
  limits of a GPS height.
- The daemon runs from the checkout against any RB-01: `--config`, `--bridge http://HOST:PORT`.
