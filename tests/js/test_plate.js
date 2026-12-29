// Tests of the plate's pure geometry in web/js/radaraltimeter.js: the glide gauge
// and the circuit drawing. node --test tests/js/ (make check runs them).
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const pl = require(path.join(__dirname, "..", "..", "web", "js", "radaraltimeter.js"));

const FIELD = { ident: "TEST", icao: "TEST", lengthNm: 0.4, eleFt: 300 };
const RUNNING = { raltstatus: 1, raltvalid: 1, raltft: 420, raltsource: 0, raltarmed: 50, raltcalloutsactive: 1 };

function tick(g, h) { return g.ticks.find(t => t.call && t.h === h); }

test("the scale: monotonic, and 10 ft steps apart at the bottom", () => {
    let prev = Infinity;
    for (const h of [0, 10, 20, 30, 40, 50, 100, 200, 500, 1000]) {
        const y = pl.radaraltimeterGaugeY(h);
        assert.ok(y < prev, `y(${h}) above y of the lower height`);
        prev = y;
    }
    for (const [a, b] of [[10, 20], [20, 30], [30, 40], [40, 50]])
        assert.ok(pl.radaraltimeterGaugeY(a) - pl.radaraltimeterGaugeY(b) >= 9, `${a} and ${b} at least 9 units apart`);
    assert.equal(pl.radaraltimeterGaugeY(5000), pl.radaraltimeterGaugeY(1000), "clamped at the top");
    assert.equal(pl.radaraltimeterGaugeY(-20), pl.RADARALTIMETER_GAUGE.bottom, "clamped at the ground");
});

test("callout ticks: the next armed lit, the lower armed, the called dim", () => {
    const g = pl.radaraltimeterGauge(RUNNING, true, {});
    assert.equal(tick(g, 50).cls, "radaraltimeterTickNext");
    assert.equal(tick(g, 40).cls, "radaraltimeterTickArmed");
    assert.equal(tick(g, 100).cls, "radaraltimeterTickCalled");
    const idle = pl.radaraltimeterGauge(Object.assign({}, RUNNING, { raltarmed: 0 }), true, {});
    assert.equal(tick(idle, 200).cls, "radaraltimeterTickIdle");
});

test("the pointer: the addon's height while valid, else GPS above the field", () => {
    let g = pl.radaraltimeterGauge(RUNNING, true, { field: FIELD, hAalFt: 500 });
    assert.equal(g.ptr.text, "420");
    assert.equal(g.ptr.tag, "RA");
    assert.equal(g.badges.length, 0);
    g = pl.radaraltimeterGauge(Object.assign({}, RUNNING, { raltvalid: 0, raltstatus: 4 }), true, { field: FIELD, hAalFt: 1500 });
    assert.equal(g.ptr.tag, "GPS");
    assert.equal(g.ptr.text, "↑1500");
    assert.deepEqual(g.badges.map(b => b.text), ["OUT OF RANGE"]);
    g = pl.radaraltimeterGauge(RUNNING, false, {});
    assert.equal(g.ptr, null);
    assert.deepEqual(g.badges.map(b => b.text), ["NO DATA"]);
    g = pl.radaraltimeterGauge(Object.assign({}, RUNNING, { raltsource: 1, raltcalloutsactive: 0 }), true, {});
    assert.equal(g.ptr.tag, "GPS·FLD");
    assert.deepEqual(g.badges.map(b => b.text), ["CALLOUTS OFF"]);
});

test("the 3 degree ramp and the deviation, on the approach only", () => {
    const fin = { field: FIELD, leg: "FINAL", glideFt: 300, thrNm: 300 / 318, hAalFt: 420 };
    let g = pl.radaraltimeterGauge(RUNNING, true, fin);
    assert.equal(g.ramp.active, true);
    assert.equal(g.dev.text, "+120 HIGH");
    assert.equal(g.dev.cls, "radaraltimeterAmber");
    assert.equal(g.thr, "THR 0.9 NM");
    g = pl.radaraltimeterGauge(Object.assign({}, RUNNING, { raltft: 270 }), true, fin);
    assert.equal(g.dev.text, "ON PATH");
    assert.equal(g.dev.cls, "radaraltimeterGreen");
    g = pl.radaraltimeterGauge(Object.assign({}, RUNNING, { raltft: 200 }), true, fin);
    assert.equal(g.dev.text, "−100 LOW");
    g = pl.radaraltimeterGauge(RUNNING, true, Object.assign({}, fin, { leg: "DOWNWIND" }));
    assert.equal(g.ramp.active, false);
    assert.equal(g.dev, null, "no deviation on downwind");
});

test("the circuit: the side and the end move the drawing, the leg is lit", () => {
    const e = { field: FIELD, runwayEnd: 300, side: "L", offsetNm: 0.7, leg: "DOWNWIND", x: 0, y: 0.7 };
    const left = pl.radaraltimeterCircuit(e);
    const right = pl.radaraltimeterCircuit(Object.assign({}, e, { side: "R" }));
    assert.ok(left.box.x < 0, "LH: the box to the left of the runway (landing up)");
    assert.equal(right.box.x, 0, "RH: the box to the right");
    assert.equal(left.rot, 300);
    assert.equal(pl.radaraltimeterCircuit(Object.assign({}, e, { runwayEnd: 120 })).rot, 120);
    assert.deepEqual(left.legs.filter(l => l.lit).map(l => l.leg), ["DOWNWIND"]);
    const sf = pl.radaraltimeterCircuit(Object.assign({}, e, { leg: "SHORT FINAL" }));
    assert.deepEqual(sf.legs.filter(l => l.lit).map(l => l.leg), ["FINAL"]);
    // own ship on the downwind of runway 30 LH lies south-west of the field (north up)
    const p = left.frameToScreen(0, 0.7);
    assert.ok(p.x < 0 && p.y > 0, `SW of the runway: ${JSON.stringify(p)}`);
    const far = left.frameToScreen(-5, 0);
    assert.equal(far.edge, true);
    assert.ok(Math.max(Math.abs(far.x), Math.abs(far.y)) <= 94.001);
    // everything drawn stays inside the viewBox
    for (const c of [left, right]) {
        for (const l of c.legs) {
            for (const q of [c.toScreen(l.x1, l.y1), c.toScreen(l.x2, l.y2)])
                assert.ok(Math.abs(q.x) <= 100 && Math.abs(q.y) <= 100, `${l.leg} inside: ${JSON.stringify(q)}`);
        }
    }
    assert.equal(pl.radaraltimeterCircuit({ field: FIELD, runwayEnd: null }), null);
    assert.equal(pl.radaraltimeterCircuit({}), null);
});

test("the pointer's text stays inside the gauge, above the badges and the threshold line", () => {
    const G = pl.RADARALTIMETER_GAUGE;
    for (const h of [0, 3, 10, 61, 552, 1000, 2500]) {
        const g = pl.radaraltimeterGauge(Object.assign({}, RUNNING, { raltft: h }), true, {});
        const top = g.ptr.y + g.ptr.dy + 9 - 26 * 0.75;    // the number's cap height above its baseline
        const bottom = g.ptr.y + g.ptr.dy + 31;            // the deviation line's baseline
        assert.ok(top >= 31, `h ${h}: number top ${top} below the badges (y < 31)`);
        assert.ok(bottom <= 286, `h ${h}: text bottom ${bottom} above the THR line (y 296)`);
        assert.equal(g.ptr.big, String(g.ptr.text).length <= 4);
    }
    assert.ok(G.top >= 48);
});

test("the synthetic PAPI: 2 white on the path, steps of the field's angle", () => {
    const fin = { field: FIELD, locked: true, leg: "FINAL", thrNm: 1, pathDeg: 3 };
    // height that gives `deg` at 1 NM from the threshold
    const at = deg => Math.tan(deg * Math.PI / 180) * pl.RADARALTIMETER_PAPI.ftPerNm;
    const papi = (h, e) => pl.radaraltimeterPapi(
        pl.radaraltimeterGauge(Object.assign({}, RUNNING, { raltft: h }), true, e), e);
    for (const [deg, whites] of [[2.0, 0], [2.6, 1], [3.0, 2], [3.3, 3], [4.0, 4]]) {
        const p = papi(at(deg), fin);
        assert.equal(p.whites, whites, `${deg}°: ${whites} white`);
        assert.deepEqual(p.lights.map(l => l.white), [0, 1, 2, 3].map(i => i < whites), "white on the left");
        assert.ok(Math.abs(p.angle - deg) < 1e-6);
    }
    // on the ramp's path (the gauge's ON PATH, 318 ft/NM): 2 white
    assert.equal(papi(318, fin).whites, 2);
    // a field's own angle moves the steps: 3.5° is on its path
    const steep = Object.assign({}, fin, { pathDeg: 3.5 });
    assert.equal(papi(at(3.5), steep).whites, 2);
    assert.equal(papi(at(2.9), steep).whites, 0);
    assert.equal(papi(at(3.0), steep).pathDeg, 3.5);
    // SHORT FINAL too
    assert.equal(papi(at(3.0), Object.assign({}, fin, { leg: "SHORT FINAL" })).whites, 2);
});

test("the synthetic PAPI: no lights rather than stale ones", () => {
    const fin = { field: FIELD, locked: true, leg: "FINAL", thrNm: 1, pathDeg: 3 };
    const g = pl.radaraltimeterGauge(RUNNING, true, fin);
    assert.notEqual(pl.radaraltimeterPapi(g, fin), null);
    assert.equal(pl.radaraltimeterPapi(g, Object.assign({}, fin, { locked: false })), null, "field not locked");
    assert.equal(pl.radaraltimeterPapi(g, Object.assign({}, fin, { leg: "BASE" })), null, "not on final");
    assert.equal(pl.radaraltimeterPapi(g, Object.assign({}, fin, { thrNm: 0 })), null, "over the runway");
    assert.equal(pl.radaraltimeterPapi(g, Object.assign({}, fin, { thrNm: null })), null, "no runway end");
    assert.equal(pl.radaraltimeterPapi(g, {}), null, "no field");
    // no height: the daemon dead and no GPS height
    const dead = pl.radaraltimeterGauge(RUNNING, false, {});
    assert.equal(dead.ptr, null);
    assert.equal(pl.radaraltimeterPapi(dead, fin), null, "no height");
    // the addon's height invalid: the GPS height above the field drives it
    const e = Object.assign({}, fin, { hAalFt: 318 });
    const gps = pl.radaraltimeterGauge(Object.assign({}, RUNNING, { raltvalid: 0 }), true, e);
    assert.equal(pl.radaraltimeterPapi(gps, e).whites, 2);
});

// ---- the autopilot target ---------------------------------------------------------------
const pe = require(path.join(__dirname, "..", "..", "web", "js", "patternestimator.js"));
const LIRZ = pe.patternField({ ident: "LIRZ", icao_code: "LIRZ", Lat: 43.095901, Lon: 12.5132, Ele: 212.4,
    heading: 14, length_ft: 7215 });
const FLYING = { GPSFixQuality: 1, GPSLatitude: 43.0, GPSLongitude: 12.4, GPSAltitudeMSL: 1700.4 };

const K = 6076.12 * Math.tan(3 * Math.PI / 180);       // ft per NM on 3 degrees
const est = o => Object.assign({ field: LIRZ, runwayEnd: 14, side: "L", offsetNm: 0.7, patternAltFt: 1000 }, o);

test("the circuit: base, final and threshold, for either end and side", () => {
    for (const end of [14, 194]) {
        for (const [side, s] of [["L", 1], ["R", -1]]) {
            const p = pl.radaraltimeterApPoints(est({ runwayEnd: end, side: side }), 60, 3);
            const at = p.map(w => pe.patternFrame(w.lat, w.lon, LIRZ, end));
            const thr = -LIRZ.lengthNm / 2, d = (1000 / K - 0.7) / 2;
            [[thr - d, s * 0.7], [thr - d, 0], [thr, 0]].forEach((want, i) => {
                assert.ok(Math.hypot(at[i].x - want[0], at[i].y - want[1]) < 2e-3, `${end} ${side} point ${i}`);
            });
        }
    }
    assert.deepEqual(pl.radaraltimeterApPoints(est(), 60, 3).map(w => w.cmt),
        ["RWY LIRZ 01 BASE", "RWY LIRZ 01 FINAL", "RWY LIRZ 01"]);
    assert.equal(pl.radaraltimeterApPoints({}, 60, 3), null);
    assert.equal(pl.radaraltimeterApPoints(est({ runwayEnd: null }), 60, 3), null);
});

test("the circuit's altitudes: one 3 degree line that ends on the threshold", () => {
    const p = pl.radaraltimeterApPoints(est(), 60, 3);
    assert.equal(p[2].eleFt, 697);
    const d = (1000 / K - 0.7) / 2;
    assert.ok(Math.abs(p[1].eleFt - 697 - d * K) < 1.5 && Math.abs(p[0].eleFt - 697 - (d + 0.7) * K) < 1.5);
    // the descent starts abeam the threshold: 1000 ft with the final flown twice plus the base left
    assert.ok(Math.abs((2 * d + 0.7) * K - 1000) < 1e-6);
    // a fast aircraft gets a longer final, within limits
    const far = kt => { const q = pl.radaraltimeterApPoints(est(), kt, 3); return (q[1].eleFt - 697) / K; };
    assert.ok(Math.abs(far(120) - 1.83) < 0.01 && Math.abs(far(300) - 2.5) < 0.01);
    // an unknown elevation (0) gives no altitudes at all
    const none = Object.assign({}, LIRZ, { eleFt: 0 });
    assert.deepEqual(pl.radaraltimeterApPoints(est({ field: none }), 60, 3).map(w => w.eleFt), [0, 0, 0]);
});

test("only the part of the circuit still to fly", () => {
    const thr = -LIRZ.lengthNm / 2;
    const left = o => pl.radaraltimeterApPoints(est(o), 80, 3).map(w => w.cmt.slice(11).trim());
    assert.deepEqual(left({ x: 0, y: 0.7, trk: 194, leg: "DOWNWIND" }), ["BASE", "FINAL", ""]);
    assert.deepEqual(left({ x: thr - 1.2, y: 0.65, trk: 160, leg: "DOWNWIND" }), ["FINAL", ""], "at the base point");
    assert.deepEqual(left({ x: thr - 1.2, y: 0.5, trk: 104, leg: "BASE" }), ["FINAL", ""]);
    assert.deepEqual(left({ x: thr - 1.2, y: 0.2, trk: 104, leg: "BASE" }), [""], "at the final point");
    assert.deepEqual(left({ x: thr - 5, y: 0.1, trk: 14, leg: "FINAL" }), ["FINAL", ""], "a long final");
    assert.deepEqual(left({ x: thr - 0.8, y: 0, trk: 14, leg: "FINAL" }), [""]);
    assert.deepEqual(left({ x: 0.5, y: 0, trk: 14, leg: "UPWIND" }), ["BASE", "FINAL", ""], "a touch-and-go: all of it");
});

test("the route: from here, past, then the points, the first the target, integer feet", () => {
    const r = pl.radaraltimeterApRoute(pl.radaraltimeterApPoints(est(), 60, 3), FLYING);
    assert.deepEqual(r.map(w => w.Status), [2, 1, 0, 0]);
    assert.ok(r.every(w => Number.isInteger(w.Ele)), "Waypoint.Ele is an int32: RB-01 drops the route otherwise");
});

test("RB-01's descent angle, with its range and default", () => {
    assert.equal(pl.radaraltimeterApAngle({ glide: { descentAngleDeg: 4 } }), 4);
    for (const a of [undefined, {}, { glide: { descentAngleDeg: 45 } }, { glide: { descentAngleDeg: "4" } }]) {
        assert.equal(pl.radaraltimeterApAngle(a), 3);
    }
});

test("the autopilot button shows the runway in force, on each leg", () => {
    const points = pl.radaraltimeterApPoints(est(), 60, 3);
    const sent = { label: "LIRZ 01", points: points };
    const st = (p, o, rmb) => ({ at: 1000, status: Object.assign({ Active: true, External: false,
        To: { Lat: Math.fround(p.lat), Lon: Math.fround(p.lon), Cmt: p.cmt },
        GPRMB: Object.assign({ Status: "A", Lat: Math.fround(p.lat), Lon: Math.fround(p.lon) }, rmb) }, o) });
    for (const p of points) {
        assert.equal(pl.radaraltimeterApOn(st(p), sent, 1500), "LIRZ 01");
        assert.equal(pl.radaraltimeterApOn(st(p), null, 1500), "LIRZ 01", "after a reload, from the comment");
    }
    const p = points[2];
    assert.equal(pl.radaraltimeterApOn(st(p), sent, 4500), null, "stale");
    assert.equal(pl.radaraltimeterApOn(st(p, { Active: false }), sent, 1500), null);
    assert.equal(pl.radaraltimeterApOn(st(p, { External: true }), sent, 1500), null);
    assert.equal(pl.radaraltimeterApOn(st(p, {}, { Status: "V" }), sent, 1500), null, "reached");
    assert.equal(pl.radaraltimeterApOn(st(p, {}, { Lat: 44 }), sent, 1500), null, "another route");
});

test("the autopilot refuses rather than engage blind", () => {
    const points = pl.radaraltimeterApPoints(est(), 60, 3);
    const last = { at: 1000, status: { Active: false, External: false } };
    const no = (a, s, l) => pl.radaraltimeterApRefusal(a, s, l, 1500);
    assert.equal(no(points, FLYING, last), "");
    assert.equal(no(null, FLYING, last), "NO RUNWAY");
    assert.equal(no(points, Object.assign({}, FLYING, { GPSFixQuality: 0 }), last), "NO GPS");
    assert.equal(no(points, FLYING, undefined), "NOT ENABLED");
    assert.equal(no(points, FLYING, { at: 1000, status: { External: true } }), "EXTERNAL NAV");
});
