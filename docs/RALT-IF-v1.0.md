# RALT-IF v1.0: interface of the radar altimeter addon

**Status:** v1.0, implemented by `rb-radar-altimeter` 0.1.0 (Python).
**For:** whoever writes a client of the addon: the RB-01 plate (`web/js/radaraltimeter.js`),
`tools/bridgectl.py`, or a future RB-01 consumer of the height. The plan this comes from is
roastbeef `docs/tech-debt/radar-altimeter.md`, sections 6 and 7.

The addon is a daemon with no screen. It reads a height above ground from one source (a radar
altimeter, or GPS against a field or a terrain grid, or a simulation), publishes it on RB-01's
float bridge, and raises height callouts through RB-01's alert path (`POST /alert`). It answers
commands that arrive on the bridge.

---

## 1. Transport

Both directions go through RB-01's float bridge ([bridge-float.md](bridge-float.md)).

| Direction | How |
|---|---|
| RB-01 → addon | `POST /bridge/float` with a JSON object of numbers. The addon reads it from `/bridge/float/ws`. |
| Addon → RB-01 | The addon POSTs to the same endpoint. The plate reads `/bridge/float/ws`, or `GET /bridge/float`. |

**Every value is a number.** RB-01 decodes the body into `map[string]float32`: one string,
boolean, `null` or nested value and the **whole** POST is dropped. All keys start with `ralt`.

The addon also reads, and never writes:

| What | From | Why |
|---|---|---|
| `mySituation` | `ws /situation` (100 ms) | Ground speed, bank and pitch: validity, on-ground, landed. GPS position and altitude for the GPS sources |
| status | `ws /status` (1 s) | The terrain elevation of the GPS sources' `gps_grid` (RB-01's synthetic vision grid) |
| airfields | `GET /settings/db.airfields.json` | Field elevations for `gps_field`. `Ele` is in **metres** |
| alert rows | `GET /settings/alertsMapping.json`, every 60 s | The alert type of each callout, resolved by `Id` (section 6) |

---

## 2. Setpoints (RB-01 → addon, level)

The addon applies whatever value the bridge holds, as often as it reads it. An absent key means
the configuration's default.

| Key | Values | Meaning |
|---|---|---|
| `raltenable` | 0/1 | Source and publishing on or off. Absent: `sensor.enabled` |
| `raltcallouts` | 0/1 | Callouts on or off. The height is still published. Absent: `callouts.enabled` |

The plate shows `raltenableactive` and `raltcalloutsactive` (section 4), the state in force.
The plate does not persist its toggles (plan decision D3): after an RB-01 restart the
configuration's defaults apply again.

---

## 3. Commands (RB-01 → addon, edge)

`raltcmd` / `raltarg` / `raltseq`, **always in one POST**, answered by `raltack` / `raltrc` /
`raltret`: the exactly-once procedure of [command-response.md](command-response.md).
`raltseq` is 1..65535, one more than the larger of `raltseq` and `raltack` on the bridge.

| `raltcmd` | Name | `raltarg` | Effect | `raltret` on success |
|---|---|---|---|---|
| 1 | PING | integer, \|n\| ≤ 2^24 | none: tests the round trip | the argument |
| 2 | ZERO | ignored | Stores the current raw reading of the active source as its installation offset (the antenna's height above the wheels). **On the ground only**: ground speed under 5 kt for 10 s, a fresh valid reading, \|reading\| ≤ 50 ft. Otherwise REFUSED. Not persisted: the radar's `offset_ft` in the configuration is the permanent one | the offset, in 0.1 ft |
| 3 | TESTCALL | a height of `callouts.heights_ft` (or `minimums_ft`) | Raises that callout once, as in flight. **On the ground only** (as ZERO). An audio check before flight | the height |
| 4 | SOURCE | 0–3 | Changes the source at run time (section 4, `raltsource`). Not persisted | the source |

---

## 4. Status (addon → RB-01)

All integers.

| Key | Unit | Meaning |
|---|---|---|
| `raltstatus` | code | 0 stopped (`raltenable` 0), 1 running, 2 fault (the source failed, or went quiet for `sensor.stale_s`), 3 no sensor (no serial port, no airfield within range, no grid), 4 out of range (above the sensor's maximum, or beyond `gps_field.max_distance_nm` of every field: normal in cruise) |
| `raltsource` | code | 0 radar, 1 gps_field, 2 gps_grid, 3 sim |
| `raltft` | ft | Height above ground, offset applied, ≥ 0. **0 while `raltvalid` is 0** |
| `raltvalid` | 0/1 | A height to trust now: fresh, in range, bank within `validity.max_bank_deg` (30°) and pitch within `max_pitch_deg` (20°). An attitude RB-01 does not have (no AHRS: 3276.7) does not invalidate |
| `raltvs` | fpm | Rate of change of the height: least-squares slope over `sensor.vs_window_s` (2 s). Negative is descending. Over sloping ground this is not the VSI. 0 when not valid |
| `raltarmed` | ft | The highest callout still armed, 0 if none |
| `raltlast` | ft | The last height called, 0 if none since the start |
| `raltenableactive`, `raltcalloutsactive` | 0/1 | The setpoints in force |
| `raltoffset` | 0.1 ft | The installation offset of the active source |
| `raltalive` | counter | 1..65535, +1 every keepalive (5 s). The addon is gone after 15 s without a change |

### 4.1 Publish policy

Only changed keys are posted, in one POST. State keys (`raltstatus`, `raltsource`, `raltvalid`,
`raltarmed`, `raltlast`, the two `…active`, `raltoffset`) go out at once. The meters `raltft`
and `raltvs` go out with a deadband and a period that depend on the height:

| Height | `raltft` deadband | Period at most | Why |
|---|---|---|---|
| > 1000 ft (`publish.high_ft`), or not valid | 50 ft | 2 s | Cruise: display only |
| 200–1000 ft | 10 ft | 0.5 s | |
| < 200 ft (`publish.low_ft`) | 1 ft | 0.2 s | The last 30 s of a landing, for the glide gauge and the flight log |

`raltvs` has a 50 fpm deadband in every band. When a POST goes out anyway, every changed meter
rides along. Every 5 s the whole payload goes out with `raltalive` + 1. Measured
(`tests/test_publisher.py`): about 150 POSTs for a landing from 1500 ft at 10 Hz, a few a minute
in cruise.

---

## 5. Response (addon → RB-01)

`raltack`, `raltrc`, `raltret` in one POST, once per command, with any status key the command
changed (`raltoffset` after ZERO).

| `raltrc` | Name | Meaning |
|---|---|---|
| 0 | OK | Executed |
| 1 | UNKNOWN | No such `raltcmd` |
| 2 | BADARG | `raltarg` out of range (TESTCALL of a height not configured, SOURCE not 0–3). Nothing done |
| 3 | STALE | The command was on the bridge when the addon (re)connected. **Not executed.** A client that sent it under 2 s ago resends it once |
| 4 | REFUSED | Not now: ZERO or TESTCALL in flight, or ZERO without a fresh reading |

---

## 6. Callouts

### 6.1 The rules

The callout engine is `python/rbradaraltimeter/callouts.py`, pure and tested profile by profile
(`tests/test_callouts.py`).

- **Arm.** Every height of `callouts.heights_ft` (default 200 100 50 40 30 20 10, plan decision
  D2) arms once the height has been above `arm_above_ft` (300) for `arm_for_s` (2 s) with the
  aircraft airborne (ground speed ≥ `min_ground_speed_kt`, 35 kt). That starts an approach.
- **Cross.** A height c is crossed when the previous valid sample was above c and this one is at
  or below it. Every armed height crossed in one step fires; only the **lowest** is spoken, and
  only when all gates hold: descending at `min_sink_fpm` (100) or more, airborne, and valid for
  `valid_for_s` (0.5 s). A crossing that fails a gate is not spoken later. A late call is worse
  than none.
- **Gap.** An invalid height (bank, stale, out of range) forgets the previous sample: no
  crossing across a gap, and the heights passed during it fire in silence.
- **Re-arm.** During an approach a height re-arms when the height climbs above
  c + max(`rearm_margin_ft` 20, c × `rearm_margin_pct` 20 %): go-around, bounce, touch-and-go.
- **Landed.** Ground speed under 35 kt with the height under `landed_below_ft` (3 ft) for
  `landed_for_s` (3 s), or for 10 s whatever the height reads: every height fired, the
  approach over until the next arm.
- **Minimums.** `minimums_ft` (0 = off) is spoken as MINIMUMS instead of the height of the
  same value.
- **FAIL.** A source fault for `fail_after_s` (2 s) while a height is armed and the last valid
  height was under `arm_above_ft` raises one FAIL per approach (when `fail_alert`). An
  attitude that invalidates the height is not a fault.

### 6.2 Raising an alert

Each callout is one `POST /alert` to RB-01 (`rb01.alert_url`):

```json
{"Type": 33, "Title": "", "Tts": ""}
```

- **Type** is resolved at run time from `alertsMapping.json`: the index of the row whose `Id`
  is `EVENT_TYPE_RALT_<height>`, `EVENT_TYPE_RALT_MINIMUMS` or `EVENT_TYPE_RALT_FAIL` in the
  `en-US` list. Never hard-coded: roastbeef numbers them 31–40 today, and rows added by other
  plans move them. A missing row silences that callout and is logged once.
- **Tts is always present.** With `callouts.speech` `recorded` (plan decision D4, the default)
  it is `""`: RB-01 plays the row's recorded voice at once. Leaving `Tts` out would make RB-01
  fill in the row's text and speak it late through rbvoice (RB-HLR-ALR-350). With `tts`
  (globally or per height in `speech_by_height`) it is the `tts_text` of the height, only for
  heights ≥ 100 ft: synthesis is too slow below. FAIL always sends `""`.
- **Timeout 0.3 s, no retry**: a callout late by a retry is wrong. At most
  `max_per_s` (2) a second; a call older than 0.5 s when it would go out is dropped.
- The callout rows are `Transient` in roastbeef (group `AUDIO_STATUS_AGL`): never listed in
  `/getAlerts`, and silenced on the display by its `Display_Audio_Agl_Enabled` flag (the
  setup page's VOICE ON DISPLAY). FAIL is an ordinary warning.

---

## 7. Timing

| Event | Expected |
|---|---|
| Sample to `POST /alert` | One loop turn: under 10 ms, logged per alert ("sample to POST") |
| Command to response | A few ms. The plate gives up after 2 s |
| `raltenable` to `raltenableactive` | Within one loop period (`sensor.period_s`, 0.05 s) |
| Source silent | `raltstatus` 2 after `stale_s`: 0.5 s radar, 2 s gps_field, 3 s gps_grid |
| WebSocket lost | Reconnects with backoff 0.5–30 s, for the bridge, `/situation` and `/status` alike |

---

## 8. Configuration

`/boot/firmware/rb/rb-radar-altimeter.json`, the defaults in `config/rb-radar-altimeter.json`
(every key; an absent key takes the default of `python/rbradaraltimeter/config.py`).

| Section | Keys |
|---|---|
| `bridge` | `ws_url`, `rest_url`, reconnect backoff, `http_timeout_s` |
| `rb01` | `alert_url`, `mapping_url`, `airfields_url`, `situation_ws`, `status_ws`, `alert_timeout_s` 0.3, `mapping_poll_s` 60 |
| `publish` | `keepalive_s` 5, `high_ft` 1000, `low_ft` 200, `deadband_ft` [50, 10, 1], `period_s` [2, 0.5, 0.2], `vs_deadband_fpm` 50 |
| `sensor` | `enabled`, `source` (`radar`, `gps_field`, `gps_grid`, `sim`; default `gps_field`), `period_s` 0.05, `stale_s` 0.5, `vs_window_s` 2 |
| `sensor.radar` | `driver` (`line`), `device` `/dev/ttyUSB0`, `baud` 115200, `unit` (`m`, `ft`, `cm`), `regex` (optional, first group is the number), `max_range_ft` 2500, `min_range_ft` 1, `offset_ft` 0 |
| `sensor.gps_field` | `max_distance_nm` 3, `switch_margin_nm` 0.3, `stale_s` 2 |
| `sensor.gps_grid` | `stale_s` 3 |
| `sensor.sim` | `profile` (`circuits`, `approach`, `fast`, `flare`, `goaround`, `touchandgo`, `lowpass`, `takeoff`, `jitter`, `dropout`, `bank`, `taxi`) |
| `validity` | `max_bank_deg` 30, `max_pitch_deg` 20 |
| `callouts` | section 6.1, plus `speech`, `speech_by_height`, `tts_text`, `fail_alert`, `max_per_s` |
| `log` | `level` |

The radar driver (plan decision D1 open: the sensor model is unknown) is a generic serial line
reader: one reading per line, 8N1 raw, the first number of the line (or the `regex` group) in
`unit`. A line `inf`, `nan`, `-`, `---` or `no target` is out of range (no echo); a line with
no number is counted as a bad line and ignored. A real sensor
with a binary protocol gets its own `Driver` subclass in `sources.py` (`TODO(D1)`).

---

## 9. All keys

| Key | Direction | Kind |
|---|---|---|
| `raltenable`, `raltcallouts` | RB-01 → addon | setpoint |
| `raltcmd`, `raltarg`, `raltseq` | RB-01 → addon | command |
| `raltstatus`, `raltsource`, `raltvalid`, `raltarmed`, `raltlast`, `raltenableactive`, `raltcalloutsactive`, `raltoffset` | addon → RB-01 | state |
| `raltft`, `raltvs` | addon → RB-01 | meter |
| `raltalive` | addon → RB-01 | keepalive |
| `raltack`, `raltrc`, `raltret` | addon → RB-01 | response |

Nineteen keys, held in `python/rbradaraltimeter/protocol.py`. A change here is a change there,
in the plate and in `tools/bridgectl.py`.
