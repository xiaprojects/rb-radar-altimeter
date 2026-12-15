// Tests of web/js/patternestimator.js: node --test tests/js/ (make check runs them).
// Synthetic circuits on a made-up field, plus one recorded approach
// (python/tests/fixtures/approach-20261206.csv).
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const pe = require(path.join(__dirname, "..", "..", "web", "js", "patternestimator.js"));

const FIELD = { ident: "TEST", name: "Test field", Lat: 43.0, Lon: 12.0, Ele: 100, heading: 300, length_ft: 2400 };
const FAR = { ident: "FAR", name: "Far field", Lat: 43.12, Lon: 12.12, Ele: 100, heading: 180, length_ft: 2400 };
const ELE_FT = 100 / 0.3048;
const NM_LAT = 1 / 60;
const NM_LON = 1 / (60 * Math.cos(43 * Math.PI / 180));

// A point x NM along `heading` and y NM to its left of the field.
function at(x, y, heading) {
    const h = heading * Math.PI / 180;
    const north = x * Math.cos(h) + y * Math.sin(h);
    const east = x * Math.sin(h) - y * Math.cos(h);
    return [FIELD.Lat + north * NM_LAT, FIELD.Lon + east * NM_LON];
}

// A circuit for landing on `end`, `side` L or R, as 1 Hz samples:
// [x, y, height AAL, track, gs] waypoints, flown at 80 kt.
function circuit(end, side, t0) {
    const s = side === "R" ? -1 : 1;
    const wps = [
        [4, 2.5 * s, 1500, null],        // arriving
        [1.0, 0.8 * s, 1000, null],      // joining downwind
        [-1.5, 0.8 * s, 1000, null],     // downwind
        [-1.5, 0, 600, null],            // base
        [-0.2, 0, 50, null],             // final
        [0.1, 0, 0, null]                // touchdown
    ];
    const rows = [];
    let t = t0;
    for (let i = 0; i + 1 < wps.length; i++) {
        const [x0, y0, h0] = wps[i], [x1, y1, h1] = wps[i + 1];
        const d = Math.hypot(x1 - x0, y1 - y0);
        const n = Math.max(1, Math.round(d / (80 / 3600)));
        const p0 = at(x0, y0, end), p1 = at(x1, y1, end);
        const trk = (Math.atan2((p1[1] - p0[1]) / NM_LON, (p1[0] - p0[0]) / NM_LAT) * 180 / Math.PI + 360) % 360;
        for (let k = 0; k < n; k++) {
            const f = k / n;
            rows.push({ t: t++, lat: p0[0] + f * (p1[0] - p0[0]), lon: p0[1] + f * (p1[1] - p0[1]),
                alt: ELE_FT + h0 + f * (h1 - h0), gs: 80, trk: trk });
        }
    }
    return rows;
}

function situation(r) {
    return { GPSLastFixSinceMidnightUTC: r.t, GPSFixQuality: 1, GPSLatitude: r.lat, GPSLongitude: r.lon,
        GPSAltitudeMSL: r.alt, GPSGroundSpeed: r.gs, GPSTrueCourse: r.trk };
}

function estimator(rows) {
    const est = new pe.PatternEstimator();
    est.setAirfields([FIELD, FAR]);
    return est;
}

function fly(est, rows) {
    const legs = new Set();
    for (const r of rows) {
        est.observe(situation(r));
        const e = est.estimate();
        if (e.leg) legs.add(e.leg);
    }
    return legs;
}

test("left-hand circuit: field, end, side and legs", () => {
    const est = estimator();
    const legs = fly(est, circuit(300, "L", 1000));
    const e = est.estimate();
    assert.equal(e.field.ident, "TEST");
    assert.equal(e.locked, true);
    assert.equal(e.runwayEnd, 300);
    assert.equal(e.side, "L");
    assert.equal(e.sideSource, "flown");
    for (const leg of ["DOWNWIND", "BASE", "FINAL"])
        assert.ok(legs.has(leg), `leg ${leg} shown, saw ${[...legs]}`);
});

test("right-hand circuit to the other end", () => {
    const est = estimator();
    fly(est, circuit(120, "R", 1000));
    const e = est.estimate();
    assert.equal(e.field.ident, "TEST");
    assert.equal(e.runwayEnd, 120);
    assert.equal(e.side, "R");
});

test("passing over in cruise locks nothing", () => {
    const est = estimator();
    const rows = [];
    for (let t = 0; t < 600; t++) {
        const [lat, lon] = at(-6 + t * 0.03, 0.3, 45);
        rows.push({ t: 2000 + t, lat, lon, alt: ELE_FT + 4500, gs: 108, trk: 45 });
    }
    fly(est, rows);
    assert.equal(est.estimate().locked, false);
});

test("the pilot's choice locks at once and wins", () => {
    const est = estimator();
    est.observe(situation({ t: 10, lat: 43.05, lon: 12.05, alt: 3000, gs: 100, trk: 90 }));
    est.setPilotField("FAR");
    est.setPilotEnd(180);
    fly(est, circuit(300, "L", 11).slice(0, 60));
    const e = est.estimate();
    assert.equal(e.field.ident, "FAR");
    assert.equal(e.lockReason, "pilot");
    assert.equal(e.runwayEnd, 180);
    assert.equal(e.endSource, "pilot");
});

test("patterns.json (L1) gives the side and height before the circuit is flown", () => {
    const est = estimator();
    est.setPatterns({ fields: { TEST: { pattern_alt_aal_ft: 800, ends: { "300": { side: "R" } } } } });
    est.setPilotField("TEST");
    est.setPilotEnd(300);
    est.observe(situation({ t: 10, lat: 43.05, lon: 12.05, alt: 3000, gs: 100, trk: 200 }));
    const e = est.estimate();
    assert.equal(e.side, "R");
    assert.equal(e.patternAltFt, 800);
});

test("learned sides: fewer than 5 are a hint, 5 or more a fact", () => {
    const hint = estimator();
    hint.setLearned({ fields: { TEST: { ends: { "300": { own: { L: 0, R: 3, alt_aal_ft: 700 } } } } } });
    hint.setPilotField("TEST");
    hint.setPilotEnd(300);
    hint.observe(situation({ t: 10, lat: 43.05, lon: 12.05, alt: 3000, gs: 100, trk: 200 }));
    let e = hint.estimate();
    assert.equal(e.side, "L");
    assert.equal(e.sideSource, "default");
    assert.match(e.sideHint, /R/);

    const fact = estimator();
    fact.setLearned({ fields: { TEST: { ends: { "300": { own: { L: 0, R: 6, alt_aal_ft: 700 } } } } } });
    fact.setPilotField("TEST");
    fact.setPilotEnd(300);
    fact.observe(situation({ t: 10, lat: 43.05, lon: 12.05, alt: 3000, gs: 100, trk: 200 }));
    e = fact.estimate();
    assert.equal(e.side, "R");
    assert.equal(e.patternAltFt, 700);
});

test("data clock: one sample a second, and a clock going back restarts it", () => {
    const est = estimator();
    fly(est, circuit(300, "L", 1000).slice(0, 100));
    const n = est.samples.length;
    est.observe(situation({ t: est.now + 0.4, lat: 43.0, lon: 12.0, alt: 2000, gs: 80, trk: 0 }));
    assert.equal(est.samples.length, n);
    est.observe(situation({ t: 10, lat: 43.0, lon: 12.0, alt: 2000, gs: 80, trk: 0 }));
    assert.equal(est.samples.length, 1);
    assert.equal(est.fields.length, 2, "the airfields survive a restart");
});

test("bad input is ignored, never thrown on", () => {
    const est = estimator();
    est.observe({});
    est.observe({ GPSFixQuality: 0, GPSLastFixSinceMidnightUTC: 5 });
    est.observe({ GPSLastFixSinceMidnightUTC: 6, GPSFixQuality: 1, GPSLatitude: NaN, GPSLongitude: 12, GPSAltitudeMSL: 1 });
    est.observe({ GPSLastFixSinceMidnightUTC: 7, GPSFixQuality: 1, GPSLatitude: 0, GPSLongitude: 0, GPSAltitudeMSL: 1 });
    assert.equal(est.estimate().field, null);
    est.setAirfields([{ ident: "X" }, null, FIELD]);
    assert.equal(est.fields.length, 1);
});

test("patternLegOf on the textbook positions", () => {
    const f = pe.patternField(FIELD);
    const leg = (x, y, h, trk) => {
        const [lat, lon] = at(x, y, 300);
        return pe.patternLegOf(lat, lon, trk, h, f, 300, "L", 1000);
    };
    assert.equal(leg(-0.5, 0.7, 1000, 120), "DOWNWIND");
    assert.equal(leg(-1.5, 0.4, 700, 30), "BASE");
    assert.equal(leg(-1.5, 0, 450, 300), "FINAL");
    assert.equal(leg(-0.6, 0, 100, 300), "SHORT FINAL");
    assert.equal(leg(0.8, 0.7, 4000, 120), null);
    assert.equal(leg(-0.5, 0.7, 1000, null), null);
});

test("recorded approach (fixture) locks the field it landed at", () => {
    const dir = path.join(__dirname, "..", "..", "python", "tests", "fixtures");
    const csv = fs.readFileSync(path.join(dir, "approach-20261206.csv"), "utf8").split("\n")
        .filter(l => l && !l.startsWith("#"));
    const head = csv[0].split(",");
    const est = new pe.PatternEstimator();
    est.setAirfields(JSON.parse(fs.readFileSync(path.join(dir, "approach-20261206.fields.json"), "utf8")));
    for (const line of csv.slice(1)) {
        const v = line.split(",").map(Number);
        const s = {};
        head.forEach((k, i) => { s[k] = v[i]; });
        est.observe(s);
    }
    const e = est.estimate();
    assert.equal(e.field.ident, "IT-0392");
    assert.equal(e.locked, true);
    assert.equal(e.runwayEnd, 300);
});

test("the pilot's side and end: always work, win over what is flown, belong to one field", () => {
    const est = estimator();
    fly(est, circuit(300, "L", 1000).slice(0, 150));          // on downwind, LH flown
    let e = est.estimate();
    assert.equal(e.side, "L");
    est.flipSide();
    e = est.estimate();
    assert.equal(e.side, "R");
    assert.equal(e.sideSource, "pilot");
    assert.equal(e.pilotSide, true);
    fly(est, circuit(300, "L", 1150).slice(150, 170));        // still flying LH: the pilot's R stays
    assert.equal(est.estimate().side, "R");
    est.flipSide();                                           // back to what the estimator says
    e = est.estimate();
    assert.equal(e.side, "L");
    assert.equal(e.pilotSide, false);
    est.flipEnd();
    e = est.estimate();
    assert.equal(e.runwayEnd, 120);
    assert.equal(e.endSource, "pilot");
    est.setPilotField("FAR");                                 // another field locked: the choice ends
    fly(est, [{ t: est.now + 1, lat: 43.1, lon: 12.1, alt: 3000, gs: 90, trk: 0 }]);
    est.setPilotField(null);
    assert.equal(est.pilot.ident, null);
});

test("the pilot's flip works before any lock", () => {
    const est = estimator();
    est.observe(situation({ t: 10, lat: 43.03, lon: 12.0, alt: ELE_FT + 2000, gs: 100, trk: 180 }));
    est.observe(situation({ t: 11, lat: 43.029, lon: 12.0, alt: ELE_FT + 2000, gs: 100, trk: 180 }));
    let e = est.estimate();
    assert.equal(e.locked, false);
    assert.ok(e.field, "a leading field");
    const end = e.runwayEnd, side = e.side;
    est.flipEnd();
    est.flipSide();
    e = est.estimate();
    assert.equal(e.runwayEnd, (end + 180) % 360);
    assert.notEqual(e.side, side);
});

test("the 3 degree path height at the distance to the threshold", () => {
    const est = estimator();
    est.setPilotField("TEST");
    est.setPilotEnd(300);
    const [lat, lon] = at(-2.2, 0, 300);                      // 2 NM before the threshold (half 0.2 NM)
    est.observe(situation({ t: 10, lat, lon, alt: ELE_FT + 700, gs: 80, trk: 300 }));
    const e = est.estimate();
    assert.ok(Math.abs(e.thrNm - (2.2 - 2400 / 6076.1 / 2)) < 0.02, `thrNm ${e.thrNm}`);
    assert.ok(Math.abs(e.glideFt - pe.PATTERN_PROFILE * e.thrNm) < 1e-9);
    assert.equal(e.pathDeg, 3);
});

test("papi_deg in patterns.json: the end's, else the field's, else 3; out of range ignored", () => {
    const est = estimator();
    est.setPilotField("TEST");
    est.setPilotEnd(300);
    const [lat, lon] = at(-2.2, 0, 300);
    est.observe(situation({ t: 10, lat, lon, alt: ELE_FT + 700, gs: 80, trk: 300 }));
    const tan = d => Math.tan(d * Math.PI / 180);
    est.setPatterns({ fields: { TEST: { papi_deg: 3.5 } } });
    let e = est.estimate();
    assert.equal(e.pathDeg, 3.5);
    assert.ok(Math.abs(e.glideFt - pe.PATTERN_PROFILE * e.thrNm * tan(3.5) / tan(3)) < 1e-9);
    est.setPatterns({ fields: { TEST: { papi_deg: 3.5, ends: { "300": { papi_deg: 4 } } } } });
    assert.equal(est.estimate().pathDeg, 4);
    est.setPatterns({ fields: { TEST: { papi_deg: 3.5, ends: { "120": { papi_deg: 4 } } } } });
    assert.equal(est.estimate().pathDeg, 3.5, "the other end's angle is not this one's");
    est.setPatterns({ fields: { TEST: { papi_deg: 30 } } });
    assert.equal(est.estimate().pathDeg, 3, "30 degrees is a typo");
});
