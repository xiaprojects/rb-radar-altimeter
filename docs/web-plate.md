# The plates `radaraltimeter` and `radaraltimetersetup`

| Plate | Files | Controller | For |
|---|---|---|---|
| `radaraltimeter` | `web/radaraltimeter.html`, `.css`, `web/js/radaraltimeter.js`, and `web/js/patternestimator.js` ([pattern-estimator.md](pattern-estimator.md)) | `RadaraltimeterCtrl` | flight: the circuit and the glide gauge |
| `radaraltimetersetup` | `web/radaraltimetersetup.html`, `.css`, `web/js/radaraltimetersetup.js` | `RadaraltimetersetupCtrl` | the settings, on the ground |

Both are listed under ADDONS. How RB-01 finds and loads them:
[how-addons-work.md](how-addons-work.md). The plan is roastbeef
`docs/tech-debt/radar-altimeter.md`, section 9.

## The flight page `radaraltimeter`

One page, no tabs, two halves at 480 × 480 (every block inside the round panel's circle) and at
1024 × 600 alike:

```
               ○ ○ ● ●  SYNTH PAPI 3.0°            on final only: the synthetic PAPI, an overlay
        IT-0392 30 · LH · 1,000 AAL                head: field, runway end, side, circuit height
   ┌──────────────────────┐   1000 ┬               (grey: the estimator's guess, not locked)
   │   ╭ ─ ─ ─ ─ ╮         │    500 ┼■ ◄ 552      ■ magenta: the 3° path at this distance
   │   ╎ circuit ╎ ▬30      │    200 ┼    GPS·FLD   ◄ the aircraft, RA or GPS, its height
   │   ╰ ─ ─ ─ ─ ╯  ╲       │    100 ┼    +57 HIGH  deviation (green within ±50 ft, else amber)
   │                 ╲ ➤    │     50 ┼              callout heights: next armed lit,
   │     north up        │     10 ┼              armed white, called dim
   └──────────────────────┘      ▔▔▔ THR 1.6 NM
         [ AP LIRZ 01 ]
         [ LH ]  [ ⇄ RWY ]  [ FIELD AUTO ]
```

- **The circuit**, north up, scaled to fill its half: the runway (drawn at least 26 units long),
  the circuit as a dashed rounded box on the side in use, the final, own ship (a hollow arrow
  at the edge when it is outside the drawing), traffic with its height relative to own ship in
  hundreds of feet. **No leg names**: the current leg (from the estimator, with its 5 s hold)
  is the lit side of the box, or the lit final. The drawing includes own ship when it is
  within 2.5 NM of the field, and the final reaches it on the extended centreline.
- **The glide gauge**: height above the field from 0 to 1000 ft on a logarithmic scale
  (y ∝ ln(1 + h/6)), so that 10, 20, 30, 40, 50 ft lie visibly apart at the bottom.
  - the **pointer** is `raltft` while `raltvalid`, tagged by its source (RA, GPS·FLD, GPS·GRID,
    SIM), else the GPS height above the field from the estimator, tagged GPS (white). Above
    1000 ft it stays at the top with `↑1275`;
  - the **ramp**: a magenta marker at 318 ft/NM × the distance to the threshold of the end in
    use (the 3° path to the threshold; the field's `papi_deg` when `patterns.json` sets one). Bright on BASE, FINAL and SHORT FINAL, dim otherwise;
  - the **deviation**, on BASE and FINAL only: a bar between pointer and ramp, green within
    ±50 ft ("ON PATH"), amber beyond ("+120 HIGH", "−80 LOW");
  - the **callout heights** as tick lines: the next armed (`raltarmed`) lit cyan, the lower
    armed ones white, the ones already called dim, all grey with no approach armed;
  - **badges**, only when something is not normal: NO DATA, STOPPED, SENSOR FAULT, NO SENSOR,
    OUT OF RANGE, NOT VALID, CALLOUTS OFF;
  - the distance to the threshold under the scale.
- **The synthetic PAPI**, an overlay centred at the top (above the head at 480 × 480, below it
  between the two halves at 1024 × 600): four lights like a PAPI, white above the path and red
  below, white on the left. The angle is atan(height / distance to the threshold), the height
  being the gauge's pointer (RA, else GPS), the threshold the one of the ramp; the lights are
  set, left to right, at the path −0.5°, −0.17°, +0.17°, +0.5°: below 2.5° all red, 2.5–2.83°
  one white, 2.83–3.17° two (on the path), 3.17–3.5° three, above 3.5° all white. The path is
  3° unless `papi_deg` in `patterns.json` sets the field's ([pattern-estimator.md](pattern-estimator.md)).
  - **Shown only** on FINAL and SHORT FINAL, at a locked field, with a height, more than
    0.05 NM before the threshold: otherwise no lights at all, never stale ones.
  - Labelled `SYNTH PAPI 3.0°`: it is computed from GPS and the radar altimeter, it is not the
    field's PAPI, and the field may have none. Look outside.
  - Tighter than the deviation: ±0.17° is ±18 ft at 1 NM, where ON PATH is ±50 ft. The aiming
    point is the threshold, not the PAPI's own position down the runway.
- **The buttons** always work, and the pilot's choice wins at once over the estimator, the
  patterns file and the default rule, for that field: **LH/RH** flips the side, **⇄ RWY** flips
  the runway end, **FIELD** cycles the candidate fields, then AUTO. A button lit blue is a
  pilot's choice in force; a second tap gives it back to the estimator. The end and side choices
  stay until the pilot changes them or another field is locked. Each button is a knob stop.
- **AP** sends RB-01's autopilot around the circuit to the runway shown. Off until tapped;
  a second tap disengages (`DELETE /autopilot`).
  - A tap posts a route from here over three points (`POST`, then `PUT /autopilot`): the **base**
    point, where the downwind turns to base; the **final** point, where the base meets the
    extended centreline; the **threshold**. It **replaces the route in RB-01**.
  - Only the part still to fly is sent: on base, the final point and the threshold; lined up
    inside the final point, the threshold alone; from anywhere else, all three.
  - The points carry the altitudes of one 3° path to the threshold (RB-01's
    `glide.descentAngleDeg`). The final is long enough to start down abeam the threshold: 1.22 NM
    for a 1000 ft circuit 0.7 NM wide, longer above 80 kt, 2.5 NM at most.
  - The threshold is half the runway length before the field's reference point: `db.airfields.json`
    has no surveyed thresholds. It is the point the ramp and the PAPI use.
  - While engaged, LH/RH, ⇄ RWY and FIELD send the new circuit. The estimator alone never does: when the
    plate shows another runway than the one being flown to, the button is amber.
  - It shows the target in force in RB-01 (the autopilot status, every second), green, not what
    was sent. It goes off when the threshold is abeam, when another route
    replaces it, or when the status is older than 3 s. For the next circuit, tap again.
  - It refuses, and says why: `NO RUNWAY`, `NO GPS`, `NOT ENABLED` (RB-01's `Autopilot_Enabled`
    is off), `EXTERNAL NAV` (an EFB is steering). `NO ANSWER`: sent,
    not in the status after 3.5 s.
  - **Lateral and vertical, down to 0 ft on the threshold**, and RB-01 sends both to a connected
    G5 or autopilot. **No terrain or obstacle protection**, on the final either. The first leg
    is straight from where the aircraft is: engage on the downwind. The heights are GPS heights
    and the threshold is computed: near the ground, look outside.
  - A field whose elevation is 0 in the list has none: no vertical guidance there.
  - RB-01 turns 500 m before each point, so the corners are cut. With a fast aircraft or a
    tailwind on base, expect to be lined up late (simulated: 0.26 NM out at 100 kt with 15 kt).
- **Wide panel (1024 × 600)**: the same blocks on the whole page; nothing to press in the bottom
  10 %, where a tap opens RB-01's menu bar.
- **The pattern estimator runs from start-up**, not only while the plate is open: RB-01 loads
  `addons/js/radaraltimeter.js` at start-up, and the file creates one global estimator, loads
  `patternestimator.js` with a script tag (RB-01 auto-loads only `addons/js/<name>.js`), fetches
  `/settings/db.airfields.json`, `patterns.json` and `patterns.learned.json`, and listens to
  `SituationUpdated` and `TrafficUpdated`. Opening the plate shows a history, not a cold start.
- The geometry (`radaraltimeterCircuit`, `radaraltimeterGauge`, `radaraltimeterPapi`) is pure and tested in node:
  `tests/js/test_plate.js`.

## The setup page `radaraltimetersetup`

RADAR on/off (`raltenable`), CALLOUTS on/off (`raltcallouts`), SOURCE (cycles 0–3), VOICE ON
DISPLAY, ZERO ON GROUND, TEST VOICE (a height, then TEST); the last command's result; source,
validity, liveness, offset, last call. Each control is a knob stop.

- It shares the bridge and command code with the flight page: `radaraltimeterLink()` in
  `radaraltimeter.js`, which RB-01 has loaded at start-up.
- **VOICE ON DISPLAY** toggles RB-01's `Display_Audio_Agl_Enabled` flag in `localStorage`
  (default on, read as `value != "false"`, as `switchboard.js` does). Off, the display stays
  silent for the callout rows and the headset still speaks them. It is the display's own flag,
  so it persists; the RADAR and CALLOUTS toggles do not (plan decision D3).
- **ZERO and TEST are disabled in flight** (ground speed ≥ 5 kt, or no situation). The daemon
  refuses them anyway (RALT-IF §3).
- Liveness needs a change of `raltalive` (every 5 s): the page says NO DATA for up to 5 s after
  it opens.

Both pages say they are advisory: the callouts and the circuit never replace the look outside.

## Naming

| Thing | Rule | This plate |
|---|---|---|
| File name | letters and digits, starts with a letter, no `-` | `radaraltimeter` |
| Controller | first letter upper case + `Ctrl`, a global function | `RadaraltimeterCtrl` |
| Route | `#/addons/<name>` | `#/addons/radaraltimeter` |
| CSS classes | prefixed with the name: the stylesheet is loaded on **every** page | `.radaraltimeterValue` |
| `name` constant in the controller | the file name, for `$state.get(name)` | `"radaraltimeter"` |

## Controller skeleton

```js
angular.module('appControllers').controller('RadaraltimeterCtrl', RadaraltimeterCtrl);

function RadaraltimeterCtrl($rootScope, $scope, $state, $http, $interval) {
    const name = "radaraltimeter";
    const controllerName = "RadaraltimeterCtrl";

    $scope.keypadFocus = new KeypadFocus($scope, $state, name);   // the knob

    function bridgeUpdatedEventListener(event) {
        if ($state.current.controller != controllerName) {          // left the plate
            removeEventListener("BridgeUpdated", bridgeUpdatedEventListener);
            return;
        }
        applyFrame(event.detail);   // the whole map
        $scope.$applyAsync();       // the event comes from outside AngularJS
    }

    $state.get(name).onExit = function () {
        removeEventListener("BridgeUpdated", bridgeUpdatedEventListener);
    };
    addEventListener("BridgeUpdated", bridgeUpdatedEventListener);
    loadState();                    // GET /bridge/float: the socket says nothing until a change
}
```

## Reading data

- **Listen to `BridgeUpdated`.** RB-01's `BridgeService` keeps one WebSocket for all pages and
  dispatches every frame as this DOM event. Do not open your own socket.
- **GET `/bridge/float` on entry.** The WebSocket sends nothing until a value changes, so a
  plate that just opened would stay blank for up to a keepalive.
- **Keep only your keys.** The frame holds every addon's keys.
- **Show the state in force, not what you sent.** The ON/OFF button shows `raltenableactive`.
  If the daemon refused or has not applied it yet, the pilot sees the truth.
- **Show liveness.** The plate remembers when `raltalive` last changed and shows NO DATA after
  15 s, instead of the last values of a daemon that may be dead. Do not count the value read by
  the GET on entry as a sign of life: it may be hours old.
- **Scale on display.** `raltoffset` 25 → `(25 / 10).toFixed(1)` → 2.5 ft.

## Sending

**A setpoint:** post the wanted state, nothing else.

```js
$http.post("/bridge/float", JSON.stringify({ "raltenable": 1 }));
```

**A command:** the procedure of [command-response.md](command-response.md), as `$scope.send`
does it:

```js
const seq = Math.max(Math.round(bridge.raltseq || 0), Math.round(bridge.raltack || 0)) % 65535 + 1;
$http.post("/bridge/float", JSON.stringify({ "raltcmd": code, "raltarg": arg, "raltseq": seq }));
// then, in applyFrame: if (Math.round(frame.raltack) === seq) -> read frame.raltrc, frame.raltret
```

- One command at a time: disable the buttons while one is pending.
- Time out after 2 s and say so. Do not resend by yourself, except once after STALE.
- **Numbers only.** `JSON.stringify({"x": "1"})` sends a string and RB-01 drops the whole POST.
  Use `Number(...)` on anything that comes from an `<input>`.

## The knob

RB-01 has a rotary encoder with push (the "keypad"). Every control a pilot should reach without
touching the screen gets `data-keypad="tap"` and a `data-keypad-name`; the `KeypadFocus` helper
moves between them and TAP clicks the focused one. For a value to turn (a `<select>`, a range,
a frequency), use `data-keypad="adjust"` and an `adjust` function:

```js
$scope.keypadFocus = new KeypadFocus($scope, $state, name, {
    adjust: { threshold: function (direction) { /* -1 or +1 */ } }
});
```

The reference is `roastbeef/web/RB-01/js/keypadfocus.js` and
`roastbeef/docs/tech-debt/keypad-page-navigation.md`.

## Style

- Sizes in `cqmin` (`font-size: 4cqmin`), as the other plates: the RB-01 screens are round and
  square, from 4" to 10".
- Black background, white text, green for normal, amber for caution, red for warning: the plate
  sits next to flight instruments.
- Big touch targets: gloves, turbulence.

## Developing on your computer

`python3 tools/mock_bridge.py --hmi ../roastbeef --add-ralt-rows` serves the real HMI from a
roastbeef checkout with this repository's `web/` laid over `RB-01/addons/`. Run the daemon
against it (`--source sim --profile circuits` moves the height), open
`http://127.0.0.1:8080/RB-01/`, edit, reload ([testing.md](testing.md)). The mock's
`/situation` is a parked aircraft, so the circuit shows the field it is parked on. It answers
`/autopilot` too, enough for the AP button.

Screenshots in the real HMI (stratuxrun, a replayed Montemelino approach, the daemon on
gps_field) at 480 × 480 and 1024 × 600 were checked on 2026-12-15. The script lives outside both
repositories, in `~/.cache/rb-ralt-screenshots/shots_ralt_v2.py`. Not yet seen on the physical
displays.
