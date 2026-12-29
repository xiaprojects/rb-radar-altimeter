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
    patternestimator.js: which field, which runway end, which circuit, without
    an autopilot destination (docs/pattern-estimator.md).

    Features:
        - Landing intent from the last PATTERN_WINDOW seconds of flight, never
          from the route: every field of db.airfields.json within
          PATTERN_CANDIDATE_NM is scored once a second on closure, height for
          distance, descent, slowing down, and above all on flying the legs of
          a circuit. A lock has hysteresis; a pilot's choice locks at once.
        - The runway end: the pilot's, else the one the aircraft is flying
          (final, or downwind for it), else the most headwind, else the
          preferred end of patterns.json, else the arrival direction.
        - The circuit side and height from layers, the source always given:
          flown (the downwind just flown), L1 patterns.json, L2 learned from
          own flights, L3 learned from traffic, L4 the default rule (left
          hand, 1000 ft above the field).
        - The leg of the circuit for the aircraft and for every traffic target,
          with a PATTERN_LEG_HOLD second hold.
        - Driven by the data clock (GPSLastFixSinceMidnightUTC), not the wall
          clock, so a replay or a test runs it as fast as it is fed. At most one
          sample per PATTERN_SAMPLE_PERIOD; a clock that goes backwards restarts it.

    Pure: no Angular, no DOM. The plate feeds it situation frames with observe()
    and traffic with observeTraffic(), and draws estimate(). Runs in node:
    tools/replay_patterns.js, tests/js/test_patternestimator.js.

    The weights and thresholds below were tuned on 35 recorded test aircraft flights
    (docs/validation.md); change them with the replay, never by guessing.
*/

var PATTERN_SAMPLE_PERIOD = 1.0;  // s of data time between kept samples
var PATTERN_WINDOW = 60;          // s of flight the intent is scored on
var PATTERN_HISTORY = 600;        // s kept: the cruise speed is their median
var PATTERN_CANDIDATE_NM = 10;    // fields scored
var PATTERN_RELIST = 10;          // s between re-listing the candidates
var PATTERN_DEFAULT_ALT = 1000;   // ft above the field (L4)
var PATTERN_DEFAULT_OFFSET = 0.7; // NM downwind from the runway (L4)
var PATTERN_DEFAULT_OFFSET_ULM = 0.5; // ... at an ULM strip (ident IT-*)
var PATTERN_PROFILE = 318;        // ft per NM: 3 degrees
var PATTERN_PATH_DEG = 3;         // the approach path (and the PAPI's) unless patterns.json sets papi_deg
var PATTERN_PATH_MIN_DEG = 2;     // a papi_deg outside these is ignored
var PATTERN_PATH_MAX_DEG = 6;
var PATTERN_LEG_HOLD = 5;         // s a new leg must last to be shown
var PATTERN_LEARNED_MIN = 5;      // samples for a learned side to be a fact, not a hint
var PATTERN_WIND_MIN = 4;         // kt: below this the wind does not pick the end

// Scoring. Tuned on the recorded flights (docs/validation.md).
var PATTERN_W = {
    closure: 1.0,   // approaching, not passing by
    height: 1.0,    // at circuit height near the field, or on a 3 degree profile
    descent: 0.5,   // descending towards it
    slowing: 0.5,   // slower than the cruise of the last 10 min
    circuit: 3.0,   // flying the legs of a circuit at it: nobody does by accident
    proximity: 1.0  // near it
};
var PATTERN_GROUND_SCORE = 0.9; // stopped or rolling on a field: at least this
var PATTERN_TUNE = {
    lockScore: 0.45,    // a field above this ...
    lockTime: 15,       // ... for this long (s) is locked
    switchMargin: 0.2,  // another field must beat the locked one by this ...
    switchTime: 45,     // ... for this long (s)
    offsetSigma: 0.8,   // NM: a downwind this far off the expected offset counts 1/e
    otherSide: 1.0      // a circuit on the side not expected counts this much
};
var PATTERN_FINAL_LOCK_NM = 2.0;  // lined up within this of the threshold: lock at once
var PATTERN_FINAL_LOCK_AAL = 700; // ... below this height above the field
var PATTERN_LINED_UP_NM = 0.25; // |y| of a final
var PATTERN_LINED_UP_DEG = 20;  // track off the runway heading on a final
var PATTERN_RELEASE_CLIMB = 500;  // ft above circuit height, distance growing ...
var PATTERN_RELEASE_TIME = 30;  // ... for this long: departed
var PATTERN_GROUND_TIME = 60;   // s stopped on the field: landed, released
var PATTERN_CIRCUIT_CEILING = 700; // ft above circuit height: higher is not a circuit
var PATTERN_MIN_GS = 30;        // kt: below, the aircraft is on the ground

var PATTERN_LEGS = ["ENTRY", "CROSSWIND", "DOWNWIND", "ABEAM", "BASE", "FINAL", "SHORT FINAL",
    "UPWIND", "DEPARTURE"];

function patternNum(v) {
    return (typeof v === "number" && isFinite(v)) ? v : null;
}

// a - b in (-180, 180]
function patternAngleDiff(a, b) {
    var d = ((a - b) % 360 + 540) % 360 - 180;
    return d === -180 ? 180 : d;
}

function patternDistanceNm(lat1, lon1, lat2, lon2) {
    var x = (lon2 - lon1) * Math.cos((lat1 + lat2) / 2 * Math.PI / 180);
    var y = lat2 - lat1;
    return Math.hypot(x, y) * 60;
}

// (x, y) in NM from the field's reference point: x along `heading`, y to its LEFT.
function patternFrame(lat, lon, field, heading) {
    var north = (lat - field.lat) * 60;
    var east = (lon - field.lon) * 60 * Math.cos(field.lat * Math.PI / 180);
    var h = heading * Math.PI / 180;
    return { x: north * Math.cos(h) + east * Math.sin(h), y: north * Math.sin(h) - east * Math.cos(h) };
}

function patternField(row) {
    var lat = patternNum(row.Lat), lon = patternNum(row.Lon), ele = patternNum(row.Ele);
    if (lat === null || lon === null || ele === null)
        return null;
    var ident = String(row.ident || row.gps_code || (lat.toFixed(4) + "," + lon.toFixed(4)));
    var heading = patternNum(row.heading);
    return {
        ident: ident, name: row.name || "", icao: row.icao_code || row.gps_code || ident,
        lat: lat, lon: lon, eleFt: ele / 0.3048, heading: heading,
        lengthNm: (patternNum(row.length_ft) || 2000) / 6076.1,
        ulm: ident.indexOf("IT-") === 0
    };
}

// The two ends of the one runway db.airfields.json knows, as landing headings.
function patternEnds(field) {
    if (field.heading === null)
        return [];
    return [Math.round(field.heading) % 360, Math.round(field.heading + 180) % 360];
}

/**
 * The leg of an aircraft at (lat, lon) on track trk, hAal ft above the field,
 * for a circuit to land on `end` with `side` ("L" or "R") at patternAlt.
 * null outside the circuit.
 */
function patternLegOf(lat, lon, trk, hAal, field, end, side, patternAlt) {
    if (trk === null || hAal === null)
        return null;
    var p = patternFrame(lat, lon, field, end);
    var s = side === "R" ? -1 : 1;
    var half = field.lengthNm / 2;
    var rel = patternAngleDiff(trk, end);
    var sy = s * p.y;
    var thr = p.x + half;                      // along-track distance past the threshold
    var dThr = Math.hypot(thr, p.y);
    if (hAal > patternAlt + PATTERN_CIRCUIT_CEILING)
        return (Math.abs(rel) < 45 && p.x > -half) ? "DEPARTURE" : null;
    if (Math.abs(rel) < 30 && Math.abs(p.y) < 0.35 + Math.max(0, -thr) * 0.05) {
        // A final is on a sensible profile: under 3 degrees plus 500 ft.
        if (thr < 0 && thr > -6 && hAal < Math.max(300, PATTERN_PROFILE * dThr + 500))
            return dThr < 0.5 ? "SHORT FINAL" : "FINAL";
        if (thr >= 0 && p.x < half + 1.5)
            return "UPWIND";
        if (p.x >= half + 1.5)
            return "DEPARTURE";
    }
    // The other legs: at circuit spacing (0.25-1.6 NM out) and near circuit height.
    var nearCircuitHeight = hAal > patternAlt - 500;
    if (Math.abs(patternAngleDiff(rel, 180)) < 35 && sy > 0.25 && sy < 1.6 && Math.abs(p.x) < half + 2
        && nearCircuitHeight)
        return Math.abs(thr) < 0.3 ? "ABEAM" : "DOWNWIND";
    if (Math.abs(patternAngleDiff(rel, 90 * s)) < 50 && thr < 0.3 && thr > -2.5 && sy > -0.4 && sy < 2
        && hAal < patternAlt + 300)
        return "BASE";
    if (Math.abs(patternAngleDiff(rel, -90 * s)) < 50 && p.x > half - 0.3 && p.x < half + 2.5 && sy > -0.4
        && sy < 2 && hAal > 200)
        return "CROSSWIND";
    if (Math.hypot(p.x, p.y) < 4 && hAal < patternAlt + 500 && hAal > patternAlt - 600 && sy > 0)
        return "ENTRY";
    return null;
}

var PATTERN_CIRCUIT_LEGS = { "DOWNWIND": 1, "ABEAM": 1, "BASE": 1, "FINAL": 1, "SHORT FINAL": 1, "CROSSWIND": 1 };

function PatternEstimator() {
    this.fields = [];
    this.patterns = {};     // L1, by ident
    this.learned = {};      // L2 + L3, by ident
    this.reset();
}

PatternEstimator.prototype = {
    reset: function () {
        this.now = null;
        this.samples = [];          // {t, lat, lon, alt, gs, trk, vs}
        this.candidates = [];
        this.listedAt = null;
        this.scores = {};           // ident -> {score, f: {...}}
        this.flags = {};            // ident -> [{t, circuit, end, side}]
        this.locked = null;         // field
        this.lockReason = "";
        this.leader = null;         // {ident, since}
        this.challenger = null;     // {ident, since}
        this.releaseSince = null;
        this.groundSince = null;
        this.flown = {};            // ident -> {end, side, t}
        this.pilotField = null;
        this.pilot = { ident: null, end: null, side: null };   // the pilot's end and side, for one field
        this.leg = null;
        this.legShown = null;
        this.legSince = null;
        this.situation = null;
        this.traffic = {};          // id -> last target
        this.sideCache = {};        // ident/end -> the side the layers expect
    },

    setAirfields: function (rows) {
        var out = [];
        for (var i = 0; rows && i < rows.length; i++) {
            var f = patternField(rows[i] || {});
            if (f !== null)
                out.push(f);
        }
        this.fields = out;
        this.listedAt = null;
    },

    // L1, settings/patterns.json (docs/pattern-estimator.md, "patterns.json")
    setPatterns: function (json) {
        this.patterns = (json && json.fields) || {};
        this.sideCache = {};
    },

    // L2 + L3, patterns.learned.json from tools/learn_patterns.py
    setLearned: function (json) {
        this.learned = (json && json.fields) || {};
        this.sideCache = {};
    },

    // The pilot's choice: a field ident (null to give it back to the estimator),
    // and for one field an end (landing heading) and a side ("L" or "R"), null
    // for automatic. The pilot's end and side win over everything (flown, file,
    // learned, wind, the rule) and stay until the pilot changes them or another
    // field is locked.
    setPilotField: function (ident) {
        this.pilotField = ident;
        if (ident !== null) {
            var f = this.fieldById(ident);
            if (f) {
                this.locked = f;
                this.lockReason = "pilot";
            }
        }
    },
    setPilotEnd: function (heading, ident) {
        this.pilotChoice(ident).end = heading === null || heading === undefined ? null : heading;
    },
    setPilotSide: function (side, ident) {
        this.pilotChoice(ident).side = side === "L" || side === "R" ? side : null;
    },
    // The other end / the other side of what is shown now, as the pilot's choice;
    // back to automatic when that is what the estimator would show anyway.
    flipEnd: function () {
        var e = this.estimate();
        if (!e.field || e.runwayEnd === null)
            return;
        var want = (e.runwayEnd + 180) % 360;
        this.setPilotEnd(want, e.field.ident);
        if (this.autoEnd(e.field) === want)
            this.setPilotEnd(null, e.field.ident);
    },
    flipSide: function () {
        var e = this.estimate();
        if (!e.field || e.runwayEnd === null)
            return;
        var want = e.side === "R" ? "L" : "R";
        this.setPilotSide(want, e.field.ident);
        if (this.sideFor(e.field, e.runwayEnd, true).side === want)
            this.setPilotSide(null, e.field.ident);
    },
    // The pilot's choice for a field (default: the field shown now), started afresh for a new field.
    pilotChoice: function (ident) {
        if (ident === undefined || ident === null) {
            var e = this.estimate();
            ident = e.field ? e.field.ident : this.pilotField;
        }
        if (this.pilot.ident !== ident)
            this.pilot = { ident: ident, end: null, side: null };
        return this.pilot;
    },
    autoEnd: function (field) {
        var keep = this.pilot;
        this.pilot = { ident: null, end: null, side: null };
        var end = this.endFor(field, this.situation).end;
        this.pilot = keep;
        return end;
    },

    fieldById: function (ident) {
        for (var i = 0; i < this.fields.length; i++)
            if (this.fields[i].ident === ident)
                return this.fields[i];
        return null;
    },

    dataTime: function (situation) {
        var raw = patternNum(situation.GPSLastFixSinceMidnightUTC);
        if (raw === null || raw <= 0)
            return null;
        if (this.now !== null && raw < this.now - 43200)
            raw += 86400;            // past midnight
        return raw;
    },

    observe: function (situation) {
        this.situation = situation;
        if (!(situation.GPSFixQuality > 0) && situation.GPSFixQuality !== undefined)
            return;
        var t = this.dataTime(situation);
        if (t === null)
            return;
        if (this.now !== null && t < this.now) {
            var keep = { fields: this.fields, patterns: this.patterns, learned: this.learned };
            this.reset();
            this.fields = keep.fields; this.patterns = keep.patterns; this.learned = keep.learned;
        }
        if (this.now !== null && t - this.now < PATTERN_SAMPLE_PERIOD)
            return;
        var lat = patternNum(situation.GPSLatitude), lon = patternNum(situation.GPSLongitude);
        var alt = patternNum(situation.GPSAltitudeMSL);
        if (lat === null || lon === null || alt === null || (lat === 0 && lon === 0))
            return;
        this.now = t;
        var gs = patternNum(situation.GPSGroundSpeed) || 0;
        var trk = gs >= PATTERN_MIN_GS ? patternNum(situation.GPSTrueCourse) : null;
        this.samples.push({ t: t, lat: lat, lon: lon, alt: alt, gs: gs, trk: trk });
        while (this.samples.length && this.samples[0].t < t - PATTERN_HISTORY)
            this.samples.shift();
        if (this.listedAt === null || t - this.listedAt >= PATTERN_RELIST || t < this.listedAt)
            this.relist(lat, lon);
        this.score();
        this.decide();
        // the pilot's end and side belong to one field: another lock ends them
        if (this.locked !== null && this.pilot.ident !== null && this.locked.ident !== this.pilot.ident)
            this.pilot = { ident: null, end: null, side: null };
        this.updateLeg();
    },

    relist: function (lat, lon) {
        var c = [];
        for (var i = 0; i < this.fields.length; i++) {
            var f = this.fields[i];
            if (Math.abs(f.lat - lat) > PATTERN_CANDIDATE_NM / 60)
                continue;
            if (patternDistanceNm(lat, lon, f.lat, f.lon) <= PATTERN_CANDIDATE_NM)
                c.push(f);
        }
        if (this.locked !== null && c.indexOf(this.locked) < 0)
            c.push(this.locked);
        this.candidates = c;
        this.listedAt = this.now;
    },

    patternAlt: function (field, end) {
        var p = this.patterns[field.ident];
        if (p && patternNum(p.pattern_alt_aal_ft) !== null)
            return p.pattern_alt_aal_ft;
        var l = this.learnedEnd(field, end);
        if (l && l.own && patternNum(l.own.alt_aal_ft) !== null && (l.own.L + l.own.R) >= PATTERN_LEARNED_MIN)
            return l.own.alt_aal_ft;
        return PATTERN_DEFAULT_ALT;
    },

    // The approach path angle of one end: papi_deg of the end in patterns.json, else of
    // the field, else 3 degrees. Used for the glide ramp and the plate's PAPI.
    pathDeg: function (field, end) {
        var p = this.patterns[field.ident];
        var ok = function (v) {
            return patternNum(v) !== null && v >= PATTERN_PATH_MIN_DEG && v <= PATTERN_PATH_MAX_DEG;
        };
        if (p && p.ends && end !== null) {
            for (var k in p.ends)
                if (p.ends[k] && Math.abs(patternAngleDiff(Number(k), end)) <= 15 && ok(p.ends[k].papi_deg))
                    return p.ends[k].papi_deg;
        }
        if (p && ok(p.papi_deg))
            return p.papi_deg;
        return PATTERN_PATH_DEG;
    },

    learnedEnd: function (field, end) {
        var l = this.learned[field.ident];
        if (!l || !l.ends)
            return null;
        for (var k in l.ends)
            if (Math.abs(patternAngleDiff(Number(k), end)) <= 15)
                return l.ends[k];
        return null;
    },

    // The circuit flags of the newest sample for one field: is it on a circuit
    // leg for some end and side, and which.
    // The circuit flag of the newest sample for one field: the best circuit leg
    // it is on for some end and side, weighted by how well it fits that field's
    // circuit: the downwind offset expected there, and the side expected there
    // (file, learned, else the left-hand rule). Two strips 2-3 NM apart with
    // parallel runways see the same leg; the fit tells them apart.
    circuitFlag: function (s, field) {
        var ends = patternEnds(field);
        var h = s.alt - field.eleFt;
        var best = null;
        var offset = this.offsetFor(field);
        for (var i = 0; i < ends.length; i++) {
            var alt = this.patternAlt(field, ends[i]);
            var expected = this.expectedSide(field, ends[i]);
            for (var k = 0; k < 2; k++) {
                var side = k === 0 ? "L" : "R";
                var leg = patternLegOf(s.lat, s.lon, s.trk, h, field, ends[i], side, alt);
                if (leg === null || !PATTERN_CIRCUIT_LEGS[leg])
                    continue;
                var w = 1;
                if (leg === "DOWNWIND" || leg === "ABEAM" || leg === "BASE" || leg === "CROSSWIND") {
                    var p = patternFrame(s.lat, s.lon, field, ends[i]);
                    var sy = (side === "R" ? -1 : 1) * p.y;
                    var spacing = leg === "BASE" || leg === "CROSSWIND" ? Math.max(0, sy) : sy;
                    w = 2 * (leg === "BASE" || leg === "CROSSWIND" ? Math.exp(-Math.pow(Math.max(0, spacing - offset * 1.5) / 0.5, 2))
                        : Math.exp(-Math.pow((spacing - offset) / PATTERN_TUNE.offsetSigma, 2)));
                }
                w *= side === expected ? 1 : PATTERN_TUNE.otherSide;
                if (best === null || w > best.w)
                    best = { leg: leg, end: ends[i], side: side, w: w };
            }
        }
        return best;
    },

    offsetFor: function (field) {
        var p = this.patterns[field.ident];
        if (p && patternNum(p.downwind_offset_nm) !== null)
            return p.downwind_offset_nm;
        return field.ulm ? PATTERN_DEFAULT_OFFSET_ULM : PATTERN_DEFAULT_OFFSET;
    },

    // The side the layers expect (file, learned own, learned traffic, rule), without what is flown.
    expectedSide: function (field, end) {
        var key = field.ident + "/" + end;
        var c = this.sideCache[key];
        if (c === undefined) {
            var keepFlown = this.flown[field.ident];
            delete this.flown[field.ident];
            c = this.sideFor(field, end, true).side;
            if (keepFlown)
                this.flown[field.ident] = keepFlown;
            this.sideCache[key] = c;
        }
        return c;
    },

    score: function () {
        var s = this.samples[this.samples.length - 1];
        var t = s.t;
        var win = [];
        for (var i = this.samples.length - 1; i >= 0 && this.samples[i].t >= t - PATTERN_WINDOW; i--)
            win.push(this.samples[i]);
        var first = win[win.length - 1];
        var gsList = this.samples.map(function (x) { return x.gs; }).sort(function (a, b) { return a - b; });
        var cruise = gsList[Math.floor(gsList.length / 2)];
        var gsMean = win.reduce(function (a, x) { return a + x.gs; }, 0) / win.length;
        var span = t - first.t;
        var scores = {};
        for (var c = 0; c < this.candidates.length; c++) {
            var f = this.candidates[c];
            var flags = this.flags[f.ident] || (this.flags[f.ident] = []);
            var flag = this.circuitFlag(s, f);
            flags.push({ t: t, flag: flag });
            while (flags.length && flags[0].t < t - PATTERN_WINDOW)
                flags.shift();
            if (flag && (flag.leg === "DOWNWIND" || flag.leg === "ABEAM"))
                this.flown[f.ident] = { end: flag.end, side: flag.side, t: t };
            else if (flag && (flag.leg === "FINAL" || flag.leg === "SHORT FINAL")) {
                var fl = this.flown[f.ident];
                if (!fl || fl.end !== flag.end)
                    this.flown[f.ident] = { end: flag.end, side: fl && fl.end === flag.end ? fl.side : null, t: t };
                else
                    fl.t = t;
            }
            var dNow = patternDistanceNm(s.lat, s.lon, f.lat, f.lon);
            var dThen = patternDistanceNm(first.lat, first.lon, f.lat, f.lon);
            var H = s.alt - f.eleFt;
            var pAlt = this.patternAlt(f, patternEnds(f)[0] || 0);
            var ff = {};
            ff.closure = (span > 10 && gsMean > 5)
                ? Math.max(0, Math.min(1, (dThen - dNow) / (gsMean * span / 3600))) : 0;
            var gProfile = Math.exp(-Math.pow((H - PATTERN_PROFILE * dNow) / 300, 2));
            var gCircuit = dNow < 3 ? Math.exp(-Math.pow((H - pAlt) / 400, 2)) : 0;
            ff.height = Math.max(gProfile, gCircuit);
            ff.descent = span > 10 ? Math.max(0, Math.min(1, -(s.alt - first.alt) / span * 60 / 500)) : 0;
            ff.slowing = cruise > 0 ? Math.max(0, Math.min(1, (cruise - s.gs) / (0.25 * cruise))) : 0;
            var n = 0;
            for (var k = 0; k < flags.length; k++)
                if (flags[k].flag)
                    n += flags[k].flag.w;
            ff.circuit = Math.min(1, n / Math.max(10, flags.length));
            ff.proximity = Math.max(0, 1 - dNow / PATTERN_CANDIDATE_NM);
            ff.ground = (s.gs < PATTERN_MIN_GS && dNow < f.lengthNm / 2 + 0.3 && Math.abs(H) < 150) ? 1 : 0;
            var sum = 0, wsum = 0;
            for (var key in PATTERN_W) {
                sum += PATTERN_W[key] * ff[key];
                wsum += PATTERN_W[key];
            }
            var score = sum / wsum;
            if (ff.ground && this.locked === f)
                score = Math.max(score, PATTERN_GROUND_SCORE);   // holds a lock, never makes one
            scores[f.ident] = { field: f, score: score, f: ff, d: dNow, H: H, flag: flag };
        }
        this.scores = scores;
    },

    best: function () {
        var b = null;
        for (var k in this.scores)
            if (b === null || this.scores[k].score > b.score)
                b = this.scores[k];
        return b;
    },

    decide: function () {
        var t = this.now;
        var s = this.samples[this.samples.length - 1];
        if (this.pilotField !== null) {
            var pf = this.fieldById(this.pilotField);
            if (pf) {
                this.locked = pf;
                this.lockReason = "pilot";
                return;
            }
        }
        // On final for a field: lock at once.
        for (var k in this.scores) {
            var sc = this.scores[k];
            if (sc.flag && (sc.flag.leg === "FINAL" || sc.flag.leg === "SHORT FINAL")
                && sc.d < PATTERN_FINAL_LOCK_NM + sc.field.lengthNm / 2 && sc.H < PATTERN_FINAL_LOCK_AAL
                && (this.locked === null || this.locked === sc.field || !this.scores[this.locked.ident]
                    || !this.scores[this.locked.ident].flag
                    || this.scores[this.locked.ident].flag.leg.indexOf("FINAL") < 0)) {
                if (this.locked !== sc.field)
                    this.lockReason = "final";
                this.locked = sc.field;
                this.challenger = null;
                this.releaseSince = null;
                return;
            }
        }
        var best = this.best();
        if (this.locked === null) {
            if (best === null || best.score < PATTERN_TUNE.lockScore) {
                this.leader = null;
                return;
            }
            if (this.leader === null || this.leader.ident !== best.field.ident)
                this.leader = { ident: best.field.ident, since: t };
            if (t - this.leader.since >= PATTERN_TUNE.lockTime) {
                this.locked = best.field;
                this.lockReason = "score";
                this.leader = null;
            }
            return;
        }
        // Locked: switch, or release. Never switch while stopped on the locked field.
        var cur = this.scores[this.locked.ident];
        var onLocked = cur && cur.f.ground > 0;
        if (!onLocked && best !== null && best.field !== this.locked
            && best.score > (cur ? cur.score : 0) + PATTERN_TUNE.switchMargin) {
            if (this.challenger === null || this.challenger.ident !== best.field.ident)
                this.challenger = { ident: best.field.ident, since: t };
            if (t - this.challenger.since >= PATTERN_TUNE.switchTime) {
                this.locked = best.field;
                this.lockReason = "score";
                this.challenger = null;
                return;
            }
        } else {
            this.challenger = null;
        }
        var H = s.alt - this.locked.eleFt;
        var d = patternDistanceNm(s.lat, s.lon, this.locked.lat, this.locked.lon);
        var prev = this.samples.length > 1 ? this.samples[this.samples.length - 2] : s;
        var dPrev = patternDistanceNm(prev.lat, prev.lon, this.locked.lat, this.locked.lon);
        var departing = H > this.patternAlt(this.locked, patternEnds(this.locked)[0] || 0) + PATTERN_RELEASE_CLIMB
            && d >= dPrev;
        this.releaseSince = departing ? (this.releaseSince === null ? t : this.releaseSince) : null;
        this.groundSince = s.gs < PATTERN_MIN_GS && d < 1.5 ? (this.groundSince === null ? t : this.groundSince) : null;
        if ((this.releaseSince !== null && t - this.releaseSince >= PATTERN_RELEASE_TIME)
            || (this.groundSince !== null && t - this.groundSince >= PATTERN_GROUND_TIME)) {
            this.locked = null;
            this.lockReason = "";
            this.releaseSince = this.groundSince = null;
        }
    },

    // The end in use for a field, and why.
    endFor: function (field, situation) {
        var ends = patternEnds(field);
        if (ends.length === 0)
            return { end: null, source: "" };
        if (this.pilot.ident === field.ident && this.pilot.end !== null)
            return { end: this.nearestEnd(ends, this.pilot.end), source: "pilot" };
        var fl = this.flown[field.ident];
        if (fl && this.now - fl.t <= 300)
            return { end: fl.end, source: "flown" };
        var wind = situation && situation.WindValid && patternNum(situation.WindSpeed) >= PATTERN_WIND_MIN
            ? { speed: situation.WindSpeed, from: situation.WindDirection } : null;
        if (wind !== null) {
            var bestEnd = ends[0], bestHead = -1e9;
            for (var i = 0; i < ends.length; i++) {
                var head = wind.speed * Math.cos(patternAngleDiff(wind.from, ends[i]) * Math.PI / 180);
                if (head > bestHead) {
                    bestHead = head;
                    bestEnd = ends[i];
                }
            }
            return { end: bestEnd, source: "wind" };
        }
        var p = this.patterns[field.ident];
        if (p && p.ends) {
            for (var k in p.ends)
                if (p.ends[k] && p.ends[k].preferred)
                    return { end: this.nearestEnd(ends, Number(k)), source: "file" };
        }
        // The arrival direction: the end pointing from the aircraft to the field.
        var s = this.samples[this.samples.length - 1];
        var brg = Math.atan2((field.lon - s.lon) * Math.cos(s.lat * Math.PI / 180), field.lat - s.lat) * 180 / Math.PI;
        return { end: this.nearestEnd(ends, (brg + 360) % 360), source: "arrival" };
    },

    nearestEnd: function (ends, heading) {
        var best = ends[0];
        for (var i = 1; i < ends.length; i++)
            if (Math.abs(patternAngleDiff(ends[i], heading)) < Math.abs(patternAngleDiff(best, heading)))
                best = ends[i];
        return best;
    },

    // The circuit side for an end, and the layer it comes from.
    sideFor: function (field, end, noPilot) {
        if (!noPilot && this.pilot.ident === field.ident && this.pilot.side !== null)
            return { side: this.pilot.side, source: "pilot", hint: "" };
        var fl = this.flown[field.ident];
        if (fl && fl.end === end && fl.side && this.now - fl.t <= 300)
            return { side: fl.side, source: "flown", hint: "" };
        var p = this.patterns[field.ident];
        if (p && p.ends) {
            for (var k in p.ends)
                if (Math.abs(patternAngleDiff(Number(k), end)) <= 15 && p.ends[k].side)
                    return { side: p.ends[k].side, source: "file", hint: "" };
        }
        var l = this.learnedEnd(field, end);
        var hint = "";
        var layers = [["own", "learned"], ["traffic", "traffic"]];
        for (var i = 0; l && i < layers.length; i++) {
            var x = l[layers[i][0]];
            if (!x)
                continue;
            var n = (x.L || 0) + (x.R || 0);
            var side = (x.L || 0) >= (x.R || 0) ? "L" : "R";
            if (n >= PATTERN_LEARNED_MIN)
                return { side: side, source: layers[i][1], samples: n, hint: "" };
            if (n > 0 && !hint)
                hint = side + " " + layers[i][1] + " (" + n + ")";
        }
        return { side: "L", source: "default", hint: hint };
    },

    updateLeg: function () {
        var leg = this.estimate().legNow;
        if (leg !== this.leg) {
            this.leg = leg;
            this.legSince = this.now;
        }
        if (this.legShown === null || (this.leg !== this.legShown && this.now - this.legSince >= PATTERN_LEG_HOLD))
            this.legShown = this.leg;
        // FINAL and SHORT FINAL show at once: the most urgent legs
        if (this.leg === "FINAL" || this.leg === "SHORT FINAL")
            this.legShown = this.leg;
    },

    observeTraffic: function (target) {
        var id = target.Icao_addr !== undefined ? target.Icao_addr : target.id;
        if (id === undefined)
            return;
        this.traffic[id] = target;
    },

    // Traffic in the circuit of the locked field, by leg: [{id, tail, leg, dAlt, dist}].
    trafficByLeg: function (maxAgeS) {
        var out = [];
        var e = this.estimate();
        if (!e.field || e.runwayEnd === null)
            return out;
        var f = e.field;
        var own = this.samples[this.samples.length - 1];
        for (var id in this.traffic) {
            var x = this.traffic[id];
            var lat = patternNum(x.Lat !== undefined ? x.Lat : x.lat);
            var lon = patternNum(x.Lng !== undefined ? x.Lng : x.lon);
            var alt = patternNum(x.Alt !== undefined ? x.Alt : x.alt);
            var trk = patternNum(x.Track !== undefined ? x.Track : x.trk);
            var t = patternNum(x.t);
            if (lat === null || lon === null || alt === null || x.OnGround || x.ground)
                continue;
            if (maxAgeS && t !== null && this.now !== null && this.now - t > maxAgeS)
                continue;
            var dist = patternDistanceNm(lat, lon, f.lat, f.lon);
            if (dist > 5)
                continue;
            var leg = patternLegOf(lat, lon, trk, alt - f.eleFt, f, e.runwayEnd, e.side, e.patternAltFt);
            if (leg === null || leg === "DEPARTURE")
                continue;
            var pos = patternFrame(lat, lon, f, e.runwayEnd);
            out.push({ id: id, tail: x.Tail || x.tail || "", leg: leg,
                dAlt: own ? Math.round(alt - own.alt) : null, dist: dist, x: pos.x, y: pos.y });
        }
        return out;
    },

    estimate: function () {
        var s = this.samples.length ? this.samples[this.samples.length - 1] : null;
        var none = { field: null, locked: false, confidence: 0, leg: null, runwayEnd: null, side: null,
            patternAltFt: null, candidates: [] };
        if (s === null)
            return none;
        var best = this.best();
        var field = this.locked || (best ? best.field : null);
        var cands = [];
        for (var k in this.scores)
            cands.push({ ident: k, score: this.scores[k].score });
        cands.sort(function (a, b) { return b.score - a.score; });
        if (field === null)
            return Object.assign(none, { candidates: cands.slice(0, 3) });
        var sc = this.scores[field.ident];
        var end = this.endFor(field, this.situation);
        var side = end.end !== null ? this.sideFor(field, end.end) : { side: null, source: "", hint: "" };
        var pAlt = end.end !== null ? this.patternAlt(field, end.end) : PATTERN_DEFAULT_ALT;
        var H = s.alt - field.eleFt;
        var locked = this.locked === field;
        var leg = (locked && end.end !== null) ? patternLegOf(s.lat, s.lon, s.trk, H, field, end.end, side.side, pAlt) : null;
        var pos = end.end !== null ? patternFrame(s.lat, s.lon, field, end.end) : null;
        var wind = null;
        var sit = this.situation;
        if (end.end !== null && sit && sit.WindValid && patternNum(sit.WindSpeed) !== null) {
            var a = patternAngleDiff(sit.WindDirection, end.end) * Math.PI / 180;
            wind = { from: sit.WindDirection, speed: sit.WindSpeed,
                head: sit.WindSpeed * Math.cos(a), cross: Math.abs(sit.WindSpeed * Math.sin(a)),
                crossFrom: Math.sin(a) >= 0 ? "R" : "L" };
        }
        var p = this.patterns[field.ident];
        // the approach path (3 degrees, or the field's papi_deg) to the threshold of the end
        // in use: its height at this distance
        var pathDeg = this.pathDeg(field, end.end);
        var thrNm = null;
        if (pos) {
            var past = pos.x + field.lengthNm / 2;       // > 0: past the threshold
            thrNm = past < 0 ? Math.hypot(past, pos.y) : 0;
        }
        return {
            field: field, locked: locked, lockReason: locked ? this.lockReason : "",
            confidence: sc ? sc.score : 0, features: sc ? sc.f : null,
            runwayEnd: end.end, endSource: end.source,
            side: side.side, sideSource: side.source, sideHint: side.hint || "", sideSamples: side.samples || 0,
            patternAltFt: pAlt,
            offsetNm: (p && patternNum(p.downwind_offset_nm)) || (field.ulm ? PATTERN_DEFAULT_OFFSET_ULM : PATTERN_DEFAULT_OFFSET),
            notes: (p && p.notes) || "",
            leg: locked ? this.legShown : null, legNow: leg,
            hAalFt: H, distNm: sc ? sc.d : patternDistanceNm(s.lat, s.lon, field.lat, field.lon),
            x: pos ? pos.x : null, y: pos ? pos.y : null, trk: s.trk, gs: s.gs,
            thrNm: thrNm, pathDeg: pathDeg,
            glideFt: thrNm === null ? null : PATTERN_PROFILE * thrNm * Math.tan(pathDeg * Math.PI / 180) / Math.tan(PATTERN_PATH_DEG * Math.PI / 180),
            pilotEnd: end.source === "pilot", pilotSide: side.source === "pilot",
            wind: wind, candidates: cands.slice(0, 3), t: s.t
        };
    }
};

if (typeof module !== "undefined")
    module.exports = {
        PatternEstimator: PatternEstimator, patternLegOf: patternLegOf, patternFrame: patternFrame,
        patternAngleDiff: patternAngleDiff, patternEnds: patternEnds, patternField: patternField,
        PATTERN_W: PATTERN_W, PATTERN_TUNE: PATTERN_TUNE, PATTERN_PROFILE: PATTERN_PROFILE,
        PATTERN_PATH_DEG: PATTERN_PATH_DEG
    };
