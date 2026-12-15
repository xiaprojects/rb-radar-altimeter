# The pattern estimator: which field, which runway end, which circuit

`web/js/patternestimator.js` is the brain of the flight page's circuit and glide ramp. It is a pure JS module
(no Angular, no DOM). The plate loads it from `addons/js/patternestimator.js`, and node runs it
in `tools/replay_patterns.js` and `tests/js/`. It answers three questions **without an
autopilot destination**: where is the pilot going to land, on which runway end, and where is
the aircraft in that circuit. The plan is roastbeef `docs/tech-debt/radar-altimeter.md`,
section 8. The measured results are in [validation.md](validation.md).

It is advisory. It draws a picture and names a leg. It decides nothing, and every answer carries
its source, so the pilot can see why.

## Inputs

| What | From | Call |
|---|---|---|
| The airfields | `/settings/db.airfields.json` (`Lat`, `Lon`, `Ele` in metres, one `heading`, `length_ft`) | `setAirfields(rows)` |
| L1, the builder's file | `/settings/patterns.json` (below), optional | `setPatterns(json)` |
| L2 + L3, learned | `/settings/patterns.learned.json` from `tools/learn_patterns.py`, optional | `setLearned(json)` |
| The aircraft | every `SituationUpdated` (mySituation, with `WindValid`/`WindSpeed`/`WindDirection` from RB-01's wind estimator) | `observe(situation)` |
| Traffic | every `TrafficUpdated` target | `observeTraffic(target)` |
| The pilot's choice | the plate's FIELD, ⇄ RWY and LH/RH buttons | `setPilotField(ident)`; `flipEnd()`, `flipSide()`, or `setPilotEnd(heading, ident)`, `setPilotSide(side, ident)` (null gives it back) |

It runs on the **data clock**, `GPSLastFixSinceMidnightUTC`, never the wall clock: a replay or a
test runs as fast as it is fed. It keeps at most one sample a second and the last 10 minutes. A
clock that goes back restarts it, keeping the airfields and the files.

## 1. Which field

Once a second every field within 10 NM is scored from 0 to 1 on the last 60 s of flight, a
weighted mean of:

| Feature | Weight | 1 when |
|---|---|---|
| `circuit` | 3 | The aircraft flies a leg of a circuit at that field (downwind, base, crosswind, final), weighted by how well the downwind spacing fits the field's expected offset (Gaussian, σ 0.8 NM). Nobody flies a circuit by accident |
| `closure` | 1 | Flying straight at it, not past it |
| `height` | 1 | At circuit height within 3 NM, or on a 3° profile to it |
| `proximity` | 1 | Near it (falls to 0 at 10 NM) |
| `descent` | 0.5 | Descending at 500 fpm or more |
| `slowing` | 0.5 | 25 % slower than the median ground speed of the last 10 min |

A field above 0.45 for 15 s is **locked** ("score"). Lined up on a final within 2 NM and under
700 ft above a field locks it at once ("final"). The pilot's choice locks at once and wins
("pilot"). A locked field changes only when another beats it by 0.2 for 45 s, never while the
aircraft is stopped on the locked field. A lock is released after climbing 500 ft above circuit
height while moving away for 30 s, or after 60 s stopped on the field. Stopped on the locked
field, its score is held at 0.9 at least: the ground holds a lock, it never makes one.

The weights and thresholds are `PATTERN_W` and `PATTERN_TUNE`. They were tuned with
`node tools/replay_patterns.js --tune` on the recorded flights. Change them only with that tool
and a new measurement in validation.md, never by guessing.

## 2. Which runway end

In this order, and `endSource` says which:

1. `pilot`: the pilot's choice, for that field, whether the field is locked or only leading.
   It stays until the pilot taps again or another field is locked.
2. `flown`: the end of the downwind or final flown in the last 5 min.
3. `wind`: the most headwind, when RB-01's wind estimate is valid and at least 4 kt.
4. `file`: the end marked `preferred` in patterns.json.
5. `arrival`: the end pointing from the aircraft to the field.

`db.airfields.json` has one runway per field and no thresholds: the ends are `heading` and
`heading + 180`, and a field without a heading has no end (the view then shows the field only).

## 3. Which side, and how high

The circuit side comes from layers, the first that answers, and `sideSource` names it:

| Layer | Source | Content |
|---|---|---|
| pilot | LH/RH on the plate | the side, whatever else says; kept for that field until changed or another field is locked |
| flown | the downwind just flown | the side, as a fact |
| L1 `file` | `patterns.json`, by the builder or owner | side, height, downwind offset, notes |
| L2 `learned` | `patterns.learned.json`, own circuits | side and height flown there before |
| L3 `traffic` | `patterns.learned.json`, traffic circuits | side flown by others |
| L4 `default` | the rule | left hand, 1000 ft above the field, 0.7 NM (0.5 NM at an `IT-*` ULM strip) |

L1 always wins over learned data. A learned layer with fewer than 5 circuits is a **hint**, never
a fact: the side stays at the default and `sideHint` says, for instance, "R learned (3)".
The circuit height is L1's `pattern_alt_aal_ft`, else L2's when it has 5 circuits, else 1000 ft.

### `patterns.json` (L1)

Installed by hand at `/opt/stratux/www/settings/patterns.json` (served as
`/settings/patterns.json`). An example is in `config/patterns.example.json`:

```json
{
  "version": 1,
  "fields": {
    "IT-0392": {
      "pattern_alt_aal_ft": 800,
      "downwind_offset_nm": 0.5,
      "notes": "Avoid the village north of the field.",
      "papi_deg": 3.0,
      "ends": {
        "300": { "side": "L", "preferred": true },
        "120": { "side": "R", "papi_deg": 3.5 }
      }
    }
  }
}
```

The keys of `fields` are the `ident` of db.airfields.json. The keys of `ends` are landing
headings in degrees, matched within 15°. Every key is optional. `notes` comes out in
`estimate().notes`; the plate does not show it yet. `papi_deg`, of the field or of one end
(the end's wins), is the approach path angle: the field's real PAPI angle, from 2° to 6°
(anything else is ignored), 3° by default. It comes out in `estimate().pathDeg` and sets the
glide ramp and the plate's synthetic PAPI.

### `patterns.learned.json` (L2, L3)

Written by `tools/learn_patterns.py` from datalog SQLite files, and installed next to
patterns.json:

```bash
python3 tools/learn_patterns.py --out patterns.learned.json        # every log in ../roastbeef/test-data
python3 tools/learn_patterns.py --out x.json LOG.sqlite...          # given logs
```

```json
{"version": 1, "generated": "2026-12-15T10:00:00+00:00", "logs": 35,
 "fields": {"IT-0392": {"name": "Montemelino Airfield",
   "ends": {"300": {"own":     {"L": 8, "R": 2, "alt_aal_ft": 640, "offset_nm": 0.54},
                    "traffic": {"L": 1, "R": 0, "alt_aal_ft": 590, "offset_nm": 0.84}}}}}}
```

- **own** (L2): every landing of this aircraft found in the logs, its landing track, and its
  downwind legs in the 400 s before: side, median height above the field, median offset.
- **traffic** (L3): every traffic target of the logs whose track ends low at a field (under
  300 ft above it within 1 NM, or on the ground) after flying there under 1500 ft, measured the
  same way. A target on top of the own aircraft most of the time (its own FLARM seen through
  OGN) is dropped. Traffic altitude is what the target reports, often pressure altitude, so L3
  heights are ±300 ft; its sides are what matters.

On the 35 recorded flights it finds 26 own circuits at 9 fields and only 2 traffic circuits: the
logs carry little traffic in circuits. The learned file is useful once the aircraft has flown
5 or more circuits at a field.

`estimate()` also gives `thrNm`, the distance to the threshold of the end in use (0 past it),
`pathDeg` (3, or `papi_deg`), and `glideFt = 318 × thrNm × tan(pathDeg) / tan(3°)`, the height
of that path to the threshold: the plate's glide ramp and the reference of its synthetic PAPI.

## 4. Which leg

`patternLegOf(lat, lon, trk, hAal, field, end, side, patternAlt)`, in the runway frame of the
end (x along the landing direction, y to its left, in NM, from the field's reference point):

| Leg | Where |
|---|---|
| `FINAL`, `SHORT FINAL` | Track within 30° of the runway, \|y\| < 0.35 NM (widening 0.05 per NM out), before the threshold, under a 3° profile + 500 ft. SHORT within 0.5 NM |
| `UPWIND`, `DEPARTURE` | Along the runway past the threshold; DEPARTURE beyond 1.5 NM, or anything above circuit height + 700 ft |
| `DOWNWIND`, `ABEAM` | Track reciprocal ± 35°, 0.25–1.6 NM on the circuit side, near circuit height. ABEAM within 0.3 NM of the threshold |
| `BASE` | Track ± 50° of the turn towards final, before the threshold |
| `CROSSWIND` | Track ± 50° of the turn away, past the runway end |
| `ENTRY` | Within 4 NM, near circuit height, on the circuit side, on none of the legs above |

The shown leg holds for 5 s before it changes, except FINAL and SHORT FINAL, which show at once.
The same function classifies every traffic target near the circuit (`trafficByLeg()`).

## Limits

- One runway per field, no thresholds: the reference point must lie near the runway middle,
  as on most strips. A field with crossing runways is drawn with one.
- Strips 2–3 NM apart with parallel runways (Foligno LIAF and Montefalco IT-0314, Montemelino
  IT-0392 and its neighbours) see the same circuit legs. The offset fit and the hysteresis tell
  them apart most of the time, not always: see validation.md.
- 1 Hz GPS: a leg is known within a second or two, which is all the view needs.
