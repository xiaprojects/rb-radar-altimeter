/**
 * This file is part of RB.
 *
 * Copyright (C) 2026 XIAPROJECTS SRL
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU Affero General Public License as published
 * by the Free Software Foundation, version 3.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
 * GNU Affero General Public License for more details.
 *
 * You should have received a copy of the GNU Affero General Public License
 * along with this program. If not, see <https://www.gnu.org/licenses/>.
 *
 * radaraltimeter.js: the RB-01 plate of rb-radar-altimeter (docs/web-plate.md).
 *
 * One page, two halves, at 480 x 480 (inside the round panel) and 1024 x 600:
 *   left   the circuit at the field the pattern estimator found
 *          (addons/js/patternestimator.js), north up: runway, the circuit box on
 *          the side in use with the current leg lit, own ship, traffic;
 *   right  the glide gauge: height above the field on a stretched scale, the
 *          3 degree path (magenta), the aircraft's height (moving pointer, RA or
 *          GPS), the deviation, the callout heights (next armed lit, called dim);
 *   top    on final only, a synthetic PAPI (four lights) as an overlay, centred.
 * Three buttons, always working, the pilot's choice winning over the estimator:
 * LH/RH, the runway end, the field. The setup is its own page,
 * radaraltimetersetup.html, sharing radaraltimeterLink() below.
 *
 * The contract with the daemon is docs/RALT-IF-v1.0.md:
 *   - data update: raltstatus, raltft, raltvalid... arrive in BridgeUpdated;
 *   - command-response: post raltcmd + raltarg + raltseq in ONE request, then
 *     wait for a BridgeUpdated whose raltack equals the raltseq sent.
 *
 * RB-01 loads addons/js/<name>.js at start-up and registers <Name>Ctrl, so the
 * pattern estimator below runs from start-up on, fed by SituationUpdated and
 * TrafficUpdated, and keeps its history while the plate is closed.
 *
 * The geometry (radaraltimeterCircuit, radaraltimeterGauge, radaraltimeterPapi) is pure and runs in
 * node: tests/js/test_plate.js.
 */

// ---- the pattern estimator, one for the display, from start-up -------------------------
var radaraltimeterPattern = (function () {
    const g = { est: null };
    function load(url, then) {
        fetch(url, { cache: "no-cache" }).then(function (r) {
            return r.ok ? r.json() : null;
        }).then(function (json) {
            if (json !== null) then(json);
        }).catch(function () { });
    }
    function start() {
        if (typeof PatternEstimator === "undefined" || g.est !== null) {
            return;
        }
        g.est = new PatternEstimator();
        load("/settings/db.airfields.json", function (rows) { g.est.setAirfields(rows); });
        load("/settings/patterns.json", function (json) { g.est.setPatterns(json); });             // L1
        load("/settings/patterns.learned.json", function (json) { g.est.setLearned(json); });     // L2 + L3
        addEventListener("SituationUpdated", function (event) {
            g.est.observe(event.detail);
        });
        addEventListener("TrafficUpdated", function (event) {
            const k = event.detail;
            if (k && typeof k === "object") {
                k.t = g.est.now;          // the data clock at receipt
                g.est.observeTraffic(k);
            }
        });
    }
    if (typeof document !== "undefined") {
        if (typeof PatternEstimator !== "undefined") {
            start();
        } else {
            const s = document.createElement("script");
            s.src = "addons/js/patternestimator.js";
            s.onload = start;
            document.head.appendChild(s);
        }
    }
    return g;
})();

// ---- geometry: pure, no Angular -------------------------------------------------------

const RADARALTIMETER_HEIGHTS = [200, 100, 50, 40, 30, 20, 10];
const RADARALTIMETER_STATUS = { 0: "STOPPED", 1: "RUNNING", 2: "SENSOR FAULT", 3: "NO SENSOR", 4: "OUT OF RANGE" };
const RADARALTIMETER_SOURCES = { 0: "RADAR", 1: "GPS FIELD", 2: "GPS GRID", 3: "SIM" };
const RADARALTIMETER_TAGS = { 0: "RA", 1: "GPS·FLD", 2: "GPS·GRID", 3: "SIM" };

// The gauge scale: 0 to 1000 ft above the field, logarithmic near the ground so
// that 10, 20, 30 ft lie visibly apart: y(h) = bottom - (bottom - top) * ln(1 + h/6) / ln(1 + 1000/6).
const RADARALTIMETER_GAUGE = { top: 48, bottom: 283, maxFt: 1000, k: 6, onGlide: 50,
    textLow: 254 };     // the pointer's text block (number, tag, deviation) never lower than this

function radaraltimeterGaugeY(h) {
    const G = RADARALTIMETER_GAUGE;
    const v = Math.max(0, Math.min(G.maxFt, h));
    return G.bottom - (G.bottom - G.top) * Math.log(1 + v / G.k) / Math.log(1 + G.maxFt / G.k);
}

/**
 * The glide gauge for the bridge state `b` (ralt* keys), `alive`, and the
 * estimate `e` (may be empty). Everything the SVG draws, in viewBox units.
 */
function radaraltimeterGauge(b, alive, e, heights) {
    const G = RADARALTIMETER_GAUGE;
    const g = { top: G.top, bottom: G.bottom, ticks: [], badges: [], ptr: null, ramp: null, dev: null, thr: "" };
    heights = heights || RADARALTIMETER_HEIGHTS;
    const armed = alive ? Math.round(b.raltarmed || 0) : 0;
    [1000, 500].forEach(function (h) {
        g.ticks.push({ h: h, y: radaraltimeterGaugeY(h), label: String(h), call: false, cls: "radaraltimeterTickScale" });
    });
    heights.forEach(function (h) {
        let cls = "radaraltimeterTickIdle";              // no approach armed
        if (armed > 0) {
            cls = h === armed ? "radaraltimeterTickNext" : (h < armed ? "radaraltimeterTickArmed" : "radaraltimeterTickCalled");
        }
        g.ticks.push({ h: h, y: radaraltimeterGaugeY(h), label: String(h), call: true, cls: cls });
    });

    // the badges: only what is not normal
    if (!alive) {
        g.badges.push({ text: "NO DATA", cls: "radaraltimeterBadgeAmber" });
    } else {
        const st = Math.round(b.raltstatus);
        if (st !== 1) {
            g.badges.push({ text: RADARALTIMETER_STATUS[st] || "STATUS " + st,
                cls: st === 2 || st === 3 ? "radaraltimeterBadgeRed" : "radaraltimeterBadgeGrey" });
        } else if (b.raltvalid !== 1) {
            g.badges.push({ text: "NOT VALID", cls: "radaraltimeterBadgeAmber" });
        }
        if (b.raltcalloutsactive === 0) {
            g.badges.push({ text: "CALLOUTS OFF", cls: "radaraltimeterBadgeAmber" });
        }
    }

    // the pointer: the addon's height while valid, else GPS height above the field
    let h = null;
    if (alive && b.raltvalid === 1 && typeof b.raltft === "number") {
        h = b.raltft;
        g.ptr = { tag: RADARALTIMETER_TAGS[Math.round(b.raltsource)] || "RA", gps: Math.round(b.raltsource) !== 0 };
    } else if (e && e.field && typeof e.hAalFt === "number" && isFinite(e.hAalFt)) {
        h = e.hAalFt;
        g.ptr = { tag: "GPS", gps: true };
    }
    if (g.ptr !== null) {
        g.ptr.h = h;
        g.ptr.y = radaraltimeterGaugeY(h);
        g.ptr.text = h > G.maxFt ? "↑" + Math.round(h) : String(Math.max(0, Math.round(h)));
        g.ptr.dy = Math.min(0, G.textLow - g.ptr.y);      // near the ground the text sits above the pointer
        g.ptr.big = g.ptr.text.length <= 4;               // "↑1275" is one character more: a size smaller
    }

    // the 3 degree path at the distance to the threshold, and the deviation on the approach
    if (e && e.field && typeof e.glideFt === "number") {
        const active = e.leg === "FINAL" || e.leg === "SHORT FINAL" || e.leg === "BASE";
        g.ramp = { h: e.glideFt, y: radaraltimeterGaugeY(e.glideFt), active: active };
        g.thr = e.thrNm > 0 ? "THR " + e.thrNm.toFixed(1) + " NM" : "";
        if (active && g.ptr !== null) {
            const d = g.ptr.h - e.glideFt;
            const ok = Math.abs(d) <= G.onGlide;
            g.dev = { y1: g.ptr.y, y2: g.ramp.y, d: d, cls: ok ? "radaraltimeterGreen" : "radaraltimeterAmber",
                text: ok ? "ON PATH" : (d > 0 ? "+" : "−") + Math.abs(Math.round(d)) + " " + (d > 0 ? "HIGH" : "LOW") };
        }
    }
    return g;
}

/**
 * The synthetic PAPI for the gauge `g` (radaraltimeterGauge) and the estimate `e`:
 * four lights in a row, white above the path and red below, from the angle of
 * the aircraft's height (the gauge's pointer: RA, else GPS) over its distance to
 * the threshold of the end in use, the same path the ramp draws (e.pathDeg, 3
 * degrees unless patterns.json sets papi_deg). The lights' settings, left to
 * right, are the path -0.5, -0.17, +0.17, +0.5 degrees: 2 white 2 red on the path.
 * Shown on FINAL and SHORT FINAL at a locked field with a height only, and not
 * over the runway: null otherwise (no lights rather than stale ones).
 * It is computed, not seen: the plate labels it SYNTH, never the field's PAPI.
 */
const RADARALTIMETER_PAPI = { steps: [-0.5, -0.17, 0.17, 0.5], minNm: 0.05, ftPerNm: 6076.12 };

function radaraltimeterPapi(g, e) {
    const P = RADARALTIMETER_PAPI;
    if (!g || g.ptr === null || g.ptr === undefined || !isFinite(g.ptr.h)) {
        return null;
    }
    if (!e || !e.field || !e.locked || (e.leg !== "FINAL" && e.leg !== "SHORT FINAL")) {
        return null;
    }
    if (typeof e.thrNm !== "number" || !isFinite(e.thrNm) || e.thrNm < P.minNm) {
        return null;
    }
    const path = (typeof e.pathDeg === "number" && isFinite(e.pathDeg)) ? e.pathDeg : 3;
    const angle = Math.atan2(Math.max(0, g.ptr.h), e.thrNm * P.ftPerNm) * 180 / Math.PI;
    const lights = P.steps.map(function (d, i) {
        return { x: 29 + 24 * i, white: angle >= path + d };
    });
    return { angle: angle, pathDeg: path, whites: lights.filter(function (l) { return l.white; }).length,
        lights: lights };
}

/**
 * The circuit drawing for the estimate `e`, in a viewBox of -100..100, north up.
 * Inside the rotated group, the runway frame is drawn "landing up": u to the
 * right of the landing direction, v towards the threshold (down), in SVG units.
 * The drawing is scaled to fill the square: the circuit box, the final, and own
 * ship when it is within RADARALTIMETER_OWN_NM of the field. Returns null
 * without a field or a runway end.
 */
const RADARALTIMETER_OWN_NM = 2.5;

function radaraltimeterCircuit(e) {
    if (!e || !e.field || e.runwayEnd === null || e.runwayEnd === undefined) {
        return null;
    }
    const s = e.side === "R" ? -1 : 1;              // +1: circuit to the left of the landing direction
    const half = Math.max(e.field.lengthNm / 2, 0.1);
    const off = e.offsetNm || 0.7;
    const margin = 0.35;                            // NM the box reaches past the runway ends
    let final = 0.6;                                // NM of final drawn past the box
    const own = (typeof e.x === "number" && typeof e.y === "number" && Math.hypot(e.x, e.y) <= RADARALTIMETER_OWN_NM)
        ? { x: e.x, y: e.y } : null;
    if (own && own.x < -half && Math.abs(own.y) < 0.5) {
        final = Math.max(final, -own.x - half - margin + 0.15);   // on the extended final: draw it to own ship
    }
    const rad = e.runwayEnd * Math.PI / 180;
    function rot(u, v) {
        return { x: u * Math.cos(rad) - v * Math.sin(rad), y: u * Math.sin(rad) + v * Math.cos(rad) };
    }
    function build(S) {
        const rwyHalf = Math.max(half * S, 13);       // the runway drawn at least 26 long
        const ends = rwyHalf + margin * S;
        const ud = -s * off * S;                      // the downwind leg (u < 0 is to the left)
        return { S: S, rwyHalf: rwyHalf, ends: ends, ud: ud, finalEnd: ends + final * S };
    }
    // scale and centre on the rotated bounding box (two passes: the runway's minimum length)
    let S = 60, k = build(S), ox = 0, oy = 0;
    for (let pass = 0; pass < 3; pass++) {
        k = build(S);
        const pts = [[0, -k.ends], [k.ud, -k.ends], [k.ud, k.ends], [0, k.finalEnd]];
        if (own) {
            pts.push([-own.y * S, -own.x * S]);
        }
        const q = pts.map(function (p) { return rot(p[0], p[1]); });
        const xs = q.map(function (p) { return p.x; }), ys = q.map(function (p) { return p.y; });
        const w = Math.max.apply(null, xs) - Math.min.apply(null, xs);
        const h = Math.max.apply(null, ys) - Math.min.apply(null, ys);
        ox = -(Math.max.apply(null, xs) + Math.min.apply(null, xs)) / 2;
        oy = -(Math.max.apply(null, ys) + Math.min.apply(null, ys)) / 2;
        S = S * 168 / Math.max(w, h, 1);
    }
    k = build(S);
    const pts = [[0, -k.ends], [k.ud, -k.ends], [k.ud, k.ends], [0, k.finalEnd]];
    if (own) {
        pts.push([-own.y * S, -own.x * S]);
    }
    const q = pts.map(function (p) { return rot(p[0], p[1]); });
    ox = -(Math.max.apply(null, q.map(function (p) { return p.x; })) + Math.min.apply(null, q.map(function (p) { return p.x; }))) / 2;
    oy = -(Math.max.apply(null, q.map(function (p) { return p.y; })) + Math.min.apply(null, q.map(function (p) { return p.y; }))) / 2;
    const c = {
        S: S, rot: e.runwayEnd, ox: ox, oy: oy,
        rwyHalf: k.rwyHalf, rwyW: 9, thr: k.rwyHalf, finalEnd: k.finalEnd,
        box: { x: Math.min(0, k.ud), y: -k.ends, w: Math.abs(k.ud), h: 2 * k.ends }
    };
    const leg = e.leg === "SHORT FINAL" ? "FINAL" : (e.leg === "ABEAM" ? "DOWNWIND" : e.leg);
    const r = 9;                                      // the box's corner radius: the legs stop short of it
    const ud = k.ud, ends = k.ends;
    const sgn = ud < 0 ? -1 : 1;
    c.legs = [
        { leg: "DOWNWIND", x1: ud, y1: -ends + r, x2: ud, y2: ends - r },
        { leg: "BASE", x1: ud - sgn * r, y1: ends, x2: 0, y2: ends },
        { leg: "FINAL", x1: 0, y1: k.rwyHalf, x2: 0, y2: k.finalEnd },
        { leg: "CROSSWIND", x1: 0, y1: -ends, x2: ud - sgn * r, y2: -ends },
        { leg: "UPWIND", x1: 0, y1: -ends, x2: 0, y2: -k.rwyHalf }
    ].map(function (l) { return Object.assign(l, { lit: l.leg === leg }); });
    // local (u, v) -> screen
    c.toScreen = function (u, v) {
        const p = rot(u, v);
        return { x: p.x + ox, y: p.y + oy };
    };
    // the runway frame of the estimator (x NM along the landing direction from the
    // field's reference point, y NM to its left) -> screen, clamped to the square
    c.frameToScreen = function (x, y) {
        const p = c.toScreen(-y * S, -x * S);
        const m = Math.max(Math.abs(p.x), Math.abs(p.y));
        return m > 94 ? { x: p.x * 94 / m, y: p.y * 94 / m, edge: true } : { x: p.x, y: p.y, edge: false };
    };
    // the runway number, upright, past the threshold on the side away from the circuit
    c.num = c.toScreen(-sgn * 14, k.rwyHalf + 4);
    return c;
}

// ---- the bridge, shared by radaraltimeter and radaraltimetersetup -----------------------

/**
 * Bridge state, liveness and the command procedure on a controller's $scope:
 * $scope.bridge, .alive, .pending, .last, .send(code, arg), .toggle(key, active).
 * onFrame() is called after every frame. Returns { tick(), destroy() }.
 */
function radaraltimeterLink($scope, $http, $state, controllerName, onFrame) {
    const URL_BRIDGE = "/bridge/float";
    const SEQ_MAX = 65535;
    const COMMAND_TIMEOUT_MS = 2000;
    const ALIVE_TIMEOUT_MS = 15000;         // 3 keepalives (publish.keepalive_s = 5)
    const CMD_NAMES = { 1: "PING", 2: "ZERO", 3: "TEST VOICE", 4: "SOURCE" };
    const RC_NAMES = { 0: "OK", 1: "UNKNOWN COMMAND", 2: "BAD ARGUMENT", 3: "STALE, NOT EXECUTED",
        4: "REFUSED (IN FLIGHT OR NO READING)" };
    let aliveValue = null;
    let aliveAt = 0;

    $scope.bridge = {};
    $scope.alive = false;
    $scope.pending = null;
    $scope.last = null;

    function applyFrame(frame) {
        Object.keys(frame).forEach(function (key) {
            if (key.indexOf("ralt") === 0) {
                $scope.bridge[key] = frame[key];
            }
        });
        if (frame.raltalive !== undefined && frame.raltalive !== aliveValue) {
            aliveValue = frame.raltalive;
            aliveAt = Date.now();
            $scope.alive = true;
        }
        if ($scope.pending !== null && Math.round(frame.raltack) === $scope.pending.seq) {
            finishCommand(Math.round(frame.raltrc), frame.raltret);
        }
        if (onFrame) {
            onFrame();
        }
    }

    function listener(event) {
        if (($scope === undefined) || ($scope === null) || $state.current.controller != controllerName) {
            removeEventListener("BridgeUpdated", listener);
            return;
        }
        applyFrame(event.detail);
        $scope.$applyAsync();
    }

    $http.get(URL_BRIDGE).then(function (response) {
        if (response.data && typeof response.data === "object") {
            const keep = aliveValue;
            applyFrame(response.data);
            if (keep === null) {
                aliveAt = 0;            // a value already there tells nothing about liveness
                $scope.alive = false;
            }
        }
    }, function () { });

    function nextSeq() {
        const last = Math.max(Math.round($scope.bridge.raltseq || 0), Math.round($scope.bridge.raltack || 0));
        return last % SEQ_MAX + 1;
    }

    $scope.send = function (code, arg, retry) {
        if ($scope.pending !== null && !retry) {
            return;
        }
        const seq = nextSeq();
        const msg = { "raltcmd": code, "raltarg": arg, "raltseq": seq };
        $scope.pending = { seq: seq, code: code, arg: arg, sentAt: Date.now(), retried: !!retry };
        $scope.pending.timer = setTimeout(function () {
            finishCommand(null, null);
            $scope.$applyAsync();
        }, COMMAND_TIMEOUT_MS);
        $http.post(URL_BRIDGE, JSON.stringify(msg)).then(function () { }, function () {
            finishCommand(null, null);
        });
    };

    function finishCommand(rc, ret) {
        const p = $scope.pending;
        if (p === null) {
            return;
        }
        clearTimeout(p.timer);
        $scope.pending = null;
        if (rc === 3 && !p.retried) {           // STALE: resend once (docs/command-response.md)
            $scope.bridge.raltack = p.seq;
            $scope.send(p.code, p.arg, true);
            return;
        }
        const what = CMD_NAMES[p.code] || ("COMMAND " + p.code);
        if (rc === null) {
            $scope.last = { ok: false, text: what + ": NO RESPONSE" };
            return;
        }
        let text = what + ": " + (RC_NAMES[rc] || ("RC " + rc));
        if (rc === 0) {
            if (p.code === 2) {
                text += ", OFFSET " + (ret / 10).toFixed(1) + " FT";
            } else if (p.code === 4) {
                text += ", " + (RADARALTIMETER_SOURCES[Math.round(ret)] || "?");
            } else if (p.code === 3) {
                text += ", " + ret + " FT";
            }
        }
        $scope.last = { ok: rc === 0, text: text };
    }

    $scope.toggle = function (key, active) {
        const msg = {};
        msg[key] = active ? 0 : 1;
        $http.post(URL_BRIDGE, JSON.stringify(msg)).then(function () { }, function () { });
    };
    $scope.sourceName = function (code) {
        return RADARALTIMETER_SOURCES[Math.round(code)] || "?";
    };
    $scope.statusText = function () {
        return $scope.alive ? (RADARALTIMETER_STATUS[Math.round($scope.bridge.raltstatus)] || "?") : "NO DATA";
    };
    $scope.aliveAgo = function () {
        return aliveAt > 0 ? Math.round((Date.now() - aliveAt) / 1000) + " s ago" : "never";
    };

    addEventListener("BridgeUpdated", listener);
    return {
        tick: function () {
            $scope.alive = aliveAt > 0 && (Date.now() - aliveAt) < ALIVE_TIMEOUT_MS;
        },
        destroy: function () {
            if ($scope.pending !== null) {
                clearTimeout($scope.pending.timer);
            }
            removeEventListener("BridgeUpdated", listener);
        }
    };
}

// ---- the plate ----------------------------------------------------------------------

function RadaraltimeterCtrl($rootScope, $scope, $state, $http, $interval) {

    const name = "radaraltimeter";
    const controllerName = String(name).charAt(0).toLocaleUpperCase() + String(name).slice(1) + "Ctrl";

    $scope.p = {};
    $scope.c = null;
    $scope.g = radaraltimeterGauge({}, false, null);
    $scope.papi = null;
    $scope.own = null;
    $scope.traffic = [];
    $scope.pilotField = null;

    $scope.keypadFocus = new KeypadFocus($scope, $state, name);

    function estimate() {
        const est = radaraltimeterPattern.est;
        return est === null ? {} : est.estimate();
    }

    function drawGauge() {
        $scope.g = radaraltimeterGauge($scope.bridge, $scope.alive, $scope.p);
        $scope.papi = radaraltimeterPapi($scope.g, $scope.p);
    }

    function draw() {
        const est = radaraltimeterPattern.est;
        const e = estimate();
        $scope.p = e;
        $scope.pilotField = est !== null ? est.pilotField : null;
        const c = radaraltimeterCircuit(e);
        $scope.c = c;
        $scope.own = null;
        $scope.traffic = [];
        if (c !== null) {
            if (e.x !== null && e.x !== undefined) {
                const p = c.frameToScreen(e.x, e.y);
                $scope.own = { sx: p.x, sy: p.y, edge: p.edge, rot: e.trk === null ? 0 : e.trk };
            }
            $scope.traffic = est.trafficByLeg(10).map(function (t) {
                const p = c.frameToScreen(t.x, t.y);
                const rel = t.dAlt === null ? "" : (t.dAlt >= 0 ? "+" : "−") + String(Math.round(Math.abs(t.dAlt) / 100)).padStart(2, "0");
                return { sx: p.x, sy: p.y, rel: rel, id: t.id };
            });
        }
        drawGauge();
    }

    const link = radaraltimeterLink($scope, $http, $state, controllerName, drawGauge);

    const ticker = $interval(function () {
        link.tick();
        draw();
    }, 1000);

    $scope.runwayName = function (end) {
        if (end === null || end === undefined) {
            return "";
        }
        const n = Math.round(end / 10) % 36;
        return String(n === 0 ? 36 : n).padStart(2, "0");
    };

    // The pilot decides: each tap wins at once over the estimator, the file and the
    // default rule, for this field, and redraws now.
    $scope.flipSide = function () {
        const est = radaraltimeterPattern.est;
        if (est !== null) {
            est.flipSide();
            draw();
        }
    };
    $scope.flipEnd = function () {
        const est = radaraltimeterPattern.est;
        if (est !== null) {
            est.flipEnd();
            draw();
        }
    };
    $scope.nextField = function () {
        const est = radaraltimeterPattern.est;
        if (est === null) {
            return;
        }
        const c = ($scope.p.candidates || []).map(function (x) { return x.ident; });
        const i = est.pilotField === null ? -1 : c.indexOf(est.pilotField);
        est.setPilotField(i + 1 < c.length ? c[i + 1] : null);
        draw();
    };

    $state.get(name).onEnter = function () { };
    $state.get(name).onExit = function () {
        link.destroy();
    };
    $scope.$on("$destroy", function () {
        $interval.cancel(ticker);
        link.destroy();
    });

    draw();
}

if (typeof angular !== "undefined") {
    angular.module('appControllers').controller('RadaraltimeterCtrl', RadaraltimeterCtrl);
}

if (typeof module !== "undefined") {
    module.exports = { radaraltimeterGauge: radaraltimeterGauge, radaraltimeterGaugeY: radaraltimeterGaugeY,
        radaraltimeterCircuit: radaraltimeterCircuit, RADARALTIMETER_GAUGE: RADARALTIMETER_GAUGE,
        radaraltimeterPapi: radaraltimeterPapi, RADARALTIMETER_PAPI: RADARALTIMETER_PAPI };
}
