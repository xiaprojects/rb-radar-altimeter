# Validation on recorded flights

Measured on 2026-12-15 with `tools/replay_sqlite.py` and `tools/replay_patterns.js` on the 35
flight logs of the test aircraft in `roastbeef/test-data/` (one aircraft, central Italy, April to December
2026). Everything here is a measurement, reproducible with:

```bash
python3 tools/replay_sqlite.py --rate 10 --patterns \
    --patterns-args "--wind ../roastbeef/web/RB-01/services/windestimator.js"     # about 1 minute
```

**The airfield database.** Every number below was measured on 2026-12-15 against roastbeef's
`web/settings/db.airfields.json` **without Molinella IT-0315**. The owner removed that field
from the database on 2026-12-15 because it is not active. Callouts and pattern estimates were
measured again together, so they come from the same database. The callout results are
identical with and without it: Molinella was never the nearest field at a landing. The pattern
estimator results changed a lot (see below), because Molinella was the strip it confused with
Montemelino.

**No radar altimeter was flown.** The sensor is not known yet (plan decision D1). Every height
below comes from the GPS sources, which are what the addon offers without the sensor and what
the replay can check. The callout engine is the same for every source. What these numbers
measure is the engine and the GPS sources, **not** a radar altimeter's performance.

## The data

- 35 flights, 29 landings (ground speed from over 45 kt to under 30 kt within 1.5 NM of a field
  and at most 200 ft above it), at 9 fields: Montemelino IT-0392 (13), Foligno LIAF (8),
  Serristori IT-0373 (2), Delfina IT-0387 (2), and one each at IT-0088, IT-0154, IT-0279, LIAP,
  LIPV.
- 30 slow-downs away from a runway (aerobatics, slow flight): the negative cases. The flights
  20260419153505, 20260426175009, 20260413203819, 20260614101921 and 20261121104724 hold 30 of
  them.
- **GPS at 1 Hz.** `mySituation` is logged once a second. A landing at 400 fpm passes from 50 ft
  to 10 ft in 6 s: six samples. The "@10Hz" rows interpolate the logged samples linearly; that
  tests the engine at the live rate (RB-01 pushes `/situation` every 100 ms), but it invents no
  information between two fixes.
- The `status` rows (terrain grid) are logged every 30 s, too sparse for gps_grid, so the replay
  recomputes the grid cell from RB-01's `elevations.json` for every row, as RB-01 does live.

## Callouts

Default configuration: heights 200 100 50 40 30 20 10, armed above 300 ft, bank ≤ 30°,
pitch ≤ 20°, sink ≥ 100 fpm, ground speed ≥ 35 kt.

| Source | All 7 calls | 200 | 100 | 50 | 40 | 30 | 20 | 10 | FAIL | Calls outside a landing | Dropouts below 300 ft |
|---|---|---|---|---|---|---|---|---|---|---|---|
| gps_field, 1 Hz | 8/29 | 27 | 28 | 28 | 28 | 26 | 19 | 11 | 0 | 8 | 44 |
| gps_field, 10 Hz | 10/29 | 29 | 29 | 29 | 29 | 27 | 20 | 11 | 0 | 8 | 46 |
| gps_grid, 1 Hz | 1/29 | 36 | 30 | 32 | 30 | 22 | 15 | 9 | 0 | 19 | 45 |
| gps_grid, 10 Hz | 2/29 | 37 | 30 | 34 | 31 | 24 | 17 | 9 | 0 | 20 | 44 |

Each height column counts calls, so a height called twice in one landing (re-armed by a climb)
counts twice and a count can exceed 29.

### No call in cruise, aerobatics or taxi

**0 calls** in cruise, in the 30 aerobatic and slow-flight slow-downs, and on the ground, for
every source and rate. The 8 gps_field calls outside a landing window are all real low passes or
approaches below 200 ft:

| Flight | Calls | What happened |
|---|---|---|
| 20260524151602 | 200 | An approach to IT-0392 down to 105 ft, a go-around, then the landing |
| 20261121104724 | 200 | A low pass at 157 kt, 193 ft over Delfina IT-0387 |
| 20261128142220 | 200 | A low pass at IT-0392, 164 ft lowest |
| 20261129111104 | 200 100 50 40 30 | The log ends on short final at IT-0392 at 45 ft: a landing the logs do not show |

The low pass at 157 kt is called because the aircraft did descend through 200 ft near a field.
That is what the rules say (RALT-IF §6.1). A minimum descent rate or a maximum speed would hide
it. The pilot can mute callouts on the plate.

gps_grid adds 11 or 12 more, all "200" or "100" on approaches and low passes. Its height steps
when the aircraft crosses from one grid cell to the next (0.01°, about 1 km, one elevation per
cell): on rising ground it jumps up by tens of feet, the heights re-arm, and they are called
again ("50 40 50 40"). gps_grid is for a first test only, never for landings.

### The 10 and 20 ft calls are a GPS limit

The height on the ground after touchdown should read 0. It reads the **bias**: GPS altitude minus
the database elevation of the field.

| Bias on the ground, 29 landings | |
|---|---|
| Range | −38 to +35 ft |
| Median | +10 ft |
| Mean of \|bias\| | 15.7 ft |

- **The 10 ft call came in all 11 landings with a bias of +6 ft or less, and in none above.**
  With +19 ft the height never goes below 19 ft, so 10 cannot be crossed.
- With a negative bias the calls come early: at −38 ft (20261212140030, LIAF) "10" is spoken
  about 48 ft above the runway.
- The bias is the GPS error (vertical ±20 ft is normal) plus the database (one elevation for a
  whole strip, often rounded, and IT-0392 slopes).

This is not tuned away, and it should not be. The engine calls a height when the height it is
given crosses it. Given a radar height, which is the only reason this addon exists, the 10 and
20 calls come where they should. With GPS they cannot.

### Dropouts: the bank gate

All 44 dropouts (a valid height lost below 300 ft, gps_field 1 Hz) come from the attitude gate:
bank over 30° in the turn to final, under 300 ft. During that time no height is valid and no
call is made. A radar beam tilted 30° reads 15 % long, so the gate is right for a radar. On
these flights it cost the 200 ft call in **4 landings** (2 at 10 Hz): the aircraft was still
turning final when it passed 200 ft.

| `validity.max_bank_deg` / `max_pitch_deg` | Landings with a 200 ft call, 1 Hz | 10 Hz | Dropouts |
|---|---|---|---|
| 30 / 20 (default) | 25/29 | 27/29 | 44 |
| 60 / 30 | 29/29 | 29/29 | 0 |

The GPS sources do not tilt, so with them the gate could be wider. It stays at 30° for every
source: the configuration is made for the radar, and the plan calls these limits a sensor
property.

Flights without AHRS log a bank of 3276.7 (Stratux "invalid"). The first replay read that as a
3276° bank and dropped every call of those landings. Core now ignores any attitude beyond 360°,
as RB-01's wind estimator does (`tests/test_core.py`).

### Per landing (gps_field, 10 Hz)

| Flight | Field | Bias ft | Sink fpm | Calls |
|---|---|---|---|---|
| 20260419100247 | IT-0088 | 19 | – | 200 100 50 40 30 |
| 20260419153505 | IT-0392 | 25 | – | 200 100 50 40 (1 drop) |
| 20260426175009 | IT-0392 | 20 | 308 | 200 100 50 40 30 20 |
| 20260503110854 | IT-0373 | 5 | 413 | 200 100 50 40 30 20 |
| 20260503163632 | IT-0392 | 20 | 324 | 200 100 50 40 30 20 |
| 20260524105834 | IT-0279 | 27 | – | 200 100 50 40 30 (5 drop) |
| 20260524151602 | IT-0392 | 24 | 438 | 100 200 100 50 40 30 (9 drop) |
| 20260606104518 | LIAF | 0 | 476 | 200 100 50 40 30 20 10 (6 drop) |
| 20260606114518 | IT-0373 | 3 | 264 | 200 100 50 40 30 20 10 (1 drop) |
| 20260606170132 | IT-0392 | 14 | 472 | 200 100 50 40 30 20 (5 drop) |
| 20260413203819 | IT-0387 | 35 | – | 200 100 50 40 (2 drop) |
| 20260607110709 | IT-0392 | 10 | 455 | 200 100 50 40 30 20 |
| 20260613080703 | LIAP | 10 | 195 | 200 100 50 40 30 |
| 20260613164702 | IT-0392 | 27 | 291 | 200 100 50 40 30 20 |
| 20260614101921 | LIAF | −32 | 288 | 200 100 50 40 30 20 10 |
| 20260614112243 | IT-0392 | 27 | – | 100 50 40 30 (2 drop) |
| 20260927175640 | IT-0392 | 12 | 332 | 200 100 50 40 30 20 (2 drop) |
| 20261114103958 | LIAF | −2 | 420 | 200 100 50 40 30 20 10 (4 drop) |
| 20261114120752 | IT-0392 | 26 | – | 200 50 40 30 (1 drop) |
| 20261120075803 | LIAF | 3 | 445 | 200 100 50 40 30 20 |
| 20261121104724 | LIAF | 6 | 385 | 200 100 50 40 30 20 10 |
| 20261121114456 | IT-0392 | 14 | 249 | 200 200 100 50 40 30 |
| 20261128115049 | IT-0154 | −9 | 720 | 200 100 50 40 30 20 10 (3 drop) |
| 20261129103017 | LIAF | −22 | 304 | 200 100 50 40 30 20 10 (1 drop) |
| 20261206105435 | LIPV | −2 | 490 | 200 100 50 40 30 20 10 |
| 20261206142449 | IT-0392 | 5 | 276 | 200 100 50 40 30 20 10 |
| 20261212104837 | IT-0387 | 14 | 552 | 100 50 40 30 20 (3 drop) |
| 20261212140030 | LIAF | −38 | 445 | 200 200 100 50 40 30 20 10 (1 drop) |
| 20261212144812 | IT-0392 | −4 | 176 | 200 100 50 40 30 20 10 |

Sink is the mean from 100 to 20 ft (– where the GPS height did not pass both). "100 200 100"
is a go-around: 100, climb, re-armed, 200 and 100 again.

### Not measured

- **Latency from a sample to the voice.** The daemon logs "sample to POST" and the POST time for
  every alert it raises, but no run against a real RB-01 has been made. RB-01's own path to the
  speaker, recorded or tts, has not been measured here.
- **The radar source** against a real sensor. The line driver is tested on a FIFO with made-up
  lines only.

## Pattern estimator

`web/js/patternestimator.js` in node, on the same 29 landings and 30 slow-downs, with RB-01's
wind estimator. "Correct" means the right field was the estimate (locked or leading) for at
least 90 % of the last 3 minutes before touchdown. "Flapping" means more than one field switch
in the last 10 minutes. End and side are read at 1 NM from the field.

| Version | Database | Correct field ≥ 90 % | Locked by 1 NM | Flapping | Runway end | Side | Slow-downs locked as a landing |
|---|---|---|---|---|---|---|---|
| First version | with IT-0315 | 23/29 | 25/29 | 13 | 22/27 | 22/26 | 0/30 |
| Tightened legs, offset and side fit | with IT-0315 | 22/29 | 22/29 | 9 | 20/27 | 21/26 | 0/30 |
| Tuned | with IT-0315 | 22/29 (mean 0.90) | 23/29 | 5 | 20/27 (at lock 21) | 22/26 | 0/30 |
| **Tuned (shipped), current database** | **without IT-0315** | **26/29** (mean 0.96) | **27/29** | **4** | **24/27** (at lock 18) | **23/26** | **0/30** |

The first three rows are history, measured before Molinella was removed; the weights were tuned
then and not changed afterwards. Without the wind estimator the current database gives the
same counts (26, 27, 4, 24/27, 23/26; end at lock 16/27).

Targets were "right field ≥ 90 % of the last 3 min, locked by 1 NM, no flapping, runway end and
side found". **They are still not all met.** Where it falls short:

- **Foligno LIAF** against Montefalco IT-0314 (2.6 NM, parallel runway) and Santa Maria Rossa
  IT-0313: 20261129103017 (48 %, not locked by 1 NM, end 170 for 350).
- **Serristori IT-0373**: 20260503110854 (69 %, not locked by 1 NM, end 230 for 340).
- **Montemelino IT-0392**: 20261212144812 (78 %; locked by 1 NM, right end). With Molinella in
  the database, 4 more Montemelino landings locked it in the circuit and switched only on final.
  That was 4 of the 7 misses then. IT-0392 still has two more strips within 4 NM, and on the
  replayed 20261212144812 approach the estimator locks Santa Maria Rossa IT-0313 while the
  aircraft passes over it 5 NM south-east.
- 20261121114456: the right field, but the end is 300 for a landing on 120. The aircraft flew a
  300 downwind first.
- IT-0088 and IT-0154 have no runway heading in db.airfields.json, so no end and no side.
- Flapping in 4 landings (20260426175009, 20260503110854, 20260503163632, 20261129103017).

With the pilot's choice (one press on the plate) all of these are right at once: the estimator
is a default, not an authority.

The tune ran `node tools/replay_patterns.js --tune`, a coordinate descent over 12 parameters in
two rounds, on all 29 landings, with IT-0315 still in the database. It moved `switchMargin` 0.15 → 0.2, `switchTime` 20 → 45 s,
`offsetSigma` 0.5 → 0.8 NM and `otherSide` 0.6 → 1.0 (no penalty for the side not expected).
The objective counts flapping and slow-down locks against correct fields. **This is in-sample**:
29 landings at 9 fields, 13 at one field, no hold-out set. Expect worse at fields not in these
logs.

### Learned layers

`tools/learn_patterns.py` on the same logs finds 26 own circuits (L2) at 9 fields and 2 traffic
circuits (L3). The count is the same without IT-0315. Feeding them back (`--learned`, in-sample
again, with wind) leaves the field lock, the ends and the sides as they are (27/29 locked,
24/27, 23/26). It **lowers** the right-field count from 26 to 24 (mean 0.964 → 0.956): two
Montemelino landings (20260426175009, 20260606170132) drop from 100 % to 89 % and 87 %, just
under the 90 % mark. Montemelino's learned circuit height of 640 ft, instead of the default
1000 ft, changes how early it scores there. The runway end at the moment of lock improves,
18 → 21 of 27. Small samples at one field: this does not show that the learned layers help.
They matter on arrival at a field, before a downwind is flown, which these numbers do not
measure.
