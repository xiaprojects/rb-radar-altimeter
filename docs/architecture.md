# How the addon is built

One Python daemon (`python/rbradaraltimeter/`), one plate (`web/`), one asyncio event loop.
It started from the RB-01 addon template: the bridge, the sender, the publish policy and the
command procedure are the template's. The sources, the callout engine and the alert pusher are
new.

```
                         RB-01 (roastbeef)
  ┌─────────────────────────────────────────────────────────────────────┐
  │ /bridge/float(+ws)   POST /alert   /settings/*.json   ws /situation  ws /status │
  └────▲───────────┬───────────▲────────────────┬─────────────┬──────────────┬──────┘
       │ POST      │ frames    │ POST           │ GET         │ 10 Hz        │ 1 Hz
  ┌────┴───┐  ┌────▼───┐  ┌────┴───────┐        │             │              │
  │ Sender │  │ Bridge │  │AlertPusher │◄─ alertsMapping.json │              │
  └────▲───┘  └────┬───┘  └────▲───────┘        │             │              │
       │           │ on_frame  │ calls     airfields      gs, attitude,  terrain
  ┌────┴───┐  ┌────▼───────────┴──┐               │       GPS position     │
  │ Policy │◄─│       Core        │◄── Sample ── Source ◄──────┴──────────────┘
  └────────┘  │ setpoints, commands│              radar (serial) | gps_field |
              │ validity, offset,  │              gps_grid | sim
              │ vs, CalloutEngine  │
              └────────────────────┘
               the loop (daemon.py) owns Core, Policy and the source
```

| Part | File | Does | I/O |
|---|---|---|---|
| Protocol | `protocol.py` | Key names, status, source, command and result codes | none |
| Config | `config.py` | Defaults, load, validate; `set_bridge_base` points every RB-01 URL at one host | file |
| Sources | `sources.py` | `Sample(t, height_ft, quality, ref, gs, roll, pitch)` from one of four sources, below | serial, none |
| Sim | `sim.py` | Flight profiles as (t, height, gs) points: approach, go-around, touch-and-go, taxi... | none |
| Callouts | `callouts.py` | `CalloutEngine.step(t, h, vs, gs, valid, fault)` → the calls to make. The rules are in RALT-IF §6 | none |
| Core | `core.py` | Setpoints, commands, validity (fresh, in range, bank, pitch), offset, rate, the engine | none |
| Policy | `publisher.py` `Policy` | Which keys go out now: height-dependent deadband and period | none |
| Sender | `publisher.py` `Sender` | Posts from a single merging slot, retries with backoff | HTTP |
| Bridge | `bridge.py` | The float bridge WebSocket with backoff, GET on connect, POST | HTTP, WS |
| Alerts | `alerts.py` | Resolves alert types by `Id`, raises a call with `POST /alert` (0.3 s, no retry, 2/s) | HTTP |
| RB-01 feeds | `rb01.py` | `ws /situation`, `ws /status` with backoff; `fetch_json` | HTTP, WS |
| Daemon | `daemon.py` | The loop: tick, frames, situation, status, source swap, drain calls, statistics, last words | |
| Entry | `__main__.py` | `--config`, `--bridge`, `--source`, `--profile`, logging, signals | |

## The sources

| Source | Height | Fresh | Out of range / no sensor |
|---|---|---|---|
| `radar` | The sensor over a serial line, through a `Driver` (`LineDriver`: one ASCII reading per line, unit m/ft/cm, optional regex). Read with `loop.add_reader` on a non-blocking fd: no thread | 0.5 s | Above `max_range_ft` or "no target": out of range. No port: no sensor, reopened every 5 s |
| `gps_field` | GPS altitude minus the elevation of the nearest field in `db.airfields.json` (`Ele` m → ft), with hysteresis (`switch_margin_nm`) | 2 s | Beyond `max_distance_nm` (3 NM) of every field: out of range |
| `gps_grid` | GPS altitude minus RB-01's terrain grid cell under the aircraft, from `ws /status` | 3 s | No grid value: no sensor |
| `sim` | A profile of `sim.py`, with its own ground speed and attitude | 0.5 s | never |

The GPS sources are for testing and for aircraft without the sensor. They are **not a radar
altimeter**: a GPS altitude is ±20 ft and updates at 1 Hz on the recorded flights, and the
field's elevation is one number for the whole strip. See [validation.md](validation.md).

A change of field (gps_field) or of source is a gap for the callout engine: the height jumped,
so no crossing is taken across it.

## Rules the code follows

**Core, Policy, CalloutEngine and the sim do no I/O and read no clock.** Time is passed in. The
tests run a whole approach in milliseconds, and `tools/replay_sqlite.py` runs 35 recorded
flights through the same Core in a minute.

**One owner, no locks.** Everything is on one asyncio event loop. The serial port is read with
`add_reader`, never with a blocking call.

**A bad frame or a bad line never drops a link.** Invalid JSON is logged and skipped; a radar
line that does not parse is counted (`bad_lines`) and ignored.

**Every payload is checked** for non-finite numbers before it is posted.

**A callout is late or it is nothing.** The pusher drops a call older than 0.5 s, never retries
a POST, and the engine never speaks a crossing it could not speak at the time.

## The loop

Every `sensor.period_s` (0.05 s):

1. Read the source: every pending sample goes to `Core.on_sample`, which returns the calls.
2. `Core.tick`: a source silent for `stale_s` is a fault for the engine.
3. Drain `Core.calls` to the alert pusher (each a `POST /alert` task).
4. Ask Policy for a payload; put it in the Sender's slot.
5. A SOURCE command asked for another source: swap it.

On every bridge frame: `Core.on_frame`. A response goes out at once with the status keys that
changed. On every `/situation` frame: ground speed and attitude (`Core.on_situation`), and the
GPS sources' position. On every `/status` frame: the grid source's terrain.

Every minute a statistics line; on SIGTERM `raltstatus` 0, best effort.

## The plates

`web/radaraltimeter.html`, `.css` and `js/radaraltimeter.js` (the controller
`RadaraltimeterCtrl`), plus `js/patternestimator.js`, which the controller's file loads with a
script tag because RB-01 only loads `addons/js/<name>.js` by itself. One page: the circuit and
the glide gauge. The settings are a second plate, `radaraltimetersetup` (`RadaraltimetersetupCtrl`),
sharing `radaraltimeterLink()`. See [web-plate.md](web-plate.md) and
[pattern-estimator.md](pattern-estimator.md).
