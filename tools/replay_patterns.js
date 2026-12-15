#!/usr/bin/env node
/*
 * Replay recorded flights through web/js/patternestimator.js and measure it
 * against what the aircraft did (docs/validation.md).
 *
 *   python3 tools/replay_sqlite.py --patterns              # exports the flights and runs this
 *   node tools/replay_patterns.js --airfields DB FLIGHT.json...   [--json] [--tune]
 *       [--wind ../roastbeef/web/RB-01/services/windestimator.js] [--set w.circuit=3 --set lockScore=0.4]
 *       [--patterns patterns.json] [--learned patterns.learned.json]
 *
 * A FLIGHT.json is what replay_sqlite.py exports: rows [t, lat, lon, altFt, gs, trk,
 * vs, ias, roll, baro], traffic, landings with their truth (field, end, side) and
 * slow-downs away from a runway (the negative cases).
 *
 * Per landing: the share of the last 3 min with the right field locked, whether
 * it was locked when the aircraft came within 1 NM, field switches in the last
 * 10 min, the runway end and the side at 1 NM. Per slow-down: whether a field
 * was locked with the aircraft on its final.
 */
"use strict";

const fs = require("fs");
const path = require("path");
const pe = require(path.join(__dirname, "..", "web", "js", "patternestimator.js"));

function parseArgs(argv) {
    const a = { files: [], set: [], json: false, tune: false, wind: null, airfields: null, verbose: false,
        patterns: null, learned: null };
    for (let i = 0; i < argv.length; i++) {
        const x = argv[i];
        if (x === "--airfields") a.airfields = argv[++i];
        else if (x === "--wind") a.wind = argv[++i];
        else if (x === "--patterns") a.patterns = argv[++i];
        else if (x === "--learned") a.learned = argv[++i];
        else if (x === "--set") a.set.push(argv[++i]);
        else if (x === "--json") a.json = true;
        else if (x === "--tune") a.tune = true;
        else if (x === "-v") a.verbose = true;
        else a.files.push(x);
    }
    return a;
}

function apply(setting) {
    const [k, v] = setting.split("=");
    if (k.startsWith("w.")) pe.PATTERN_W[k.slice(2)] = Number(v);
    else pe.PATTERN_TUNE[k] = Number(v);
}

function situationOf(r) {
    return {
        GPSLastFixSinceMidnightUTC: r[0], GPSFixQuality: 1, GPSLatitude: r[1], GPSLongitude: r[2],
        GPSAltitudeMSL: r[3], GPSGroundSpeed: r[4], GPSTrueCourse: r[5], GPSVerticalSpeed: r[6],
        IndicatedAirSpeed: r[7], AHRSRoll: r[8], BaroPressureAltitude: r[9]
    };
}

function distNm(lat1, lon1, lat2, lon2) {
    const x = (lon2 - lon1) * Math.cos((lat1 + lat2) / 2 * Math.PI / 180);
    return Math.hypot(x, lat2 - lat1) * 60;
}

// L1 and L2/L3 files given on the command line, for every flight.
const LAYERS = { patterns: null, learned: null };

// Run one flight: the estimate after every row.
function run(flight, airfields, windCtor) {
    const est = new pe.PatternEstimator();
    est.setAirfields(airfields);
    if (LAYERS.patterns) est.setPatterns(LAYERS.patterns);
    if (LAYERS.learned) est.setLearned(LAYERS.learned);
    const wind = windCtor ? new windCtor() : null;
    const out = [];
    let ti = 0;
    const traffic = flight.traffic || [];
    for (const r of flight.rows) {
        const s = situationOf(r);
        while (ti < traffic.length && traffic[ti].t <= r[0])
            est.observeTraffic(traffic[ti++]);
        if (wind) {
            wind.observe(s);
            const w = wind.estimate(s);
            s.WindValid = w.valid; s.WindSpeed = w.speed; s.WindDirection = w.direction;
        }
        est.observe(s);
        const e = est.estimate();
        out.push({
            t: r[0], lat: r[1], lon: r[2], locked: e.locked ? e.field.ident : null,
            best: e.field ? e.field.ident : null, end: e.runwayEnd, endSource: e.endSource,
            side: e.side, sideSource: e.sideSource, leg: e.leg, legNow: e.legNow,
            conf: e.confidence, traffic: e.locked ? est.trafficByLeg(10).length : 0
        });
    }
    return out;
}

function evaluate(flight, trace, fieldsById) {
    const res = { landings: [], negatives: [] };
    for (const ld of flight.landings) {
        const f = fieldsById[ld.field];
        const last3 = trace.filter(x => x.t >= ld.t - 180 && x.t <= ld.t);
        const correct = last3.filter(x => x.locked === ld.field).length / Math.max(1, last3.length);
        // The moment the aircraft came within 1 NM for the last time before touchdown.
        let at1 = null;
        for (let i = trace.length - 1; i > 0; i--) {
            const x = trace[i];
            if (x.t > ld.t) continue;
            const d = distNm(x.lat, x.lon, f.Lat, f.Lon);
            const dPrev = distNm(trace[i - 1].lat, trace[i - 1].lon, f.Lat, f.Lon);
            if (d <= 1 && dPrev > 1) { at1 = x; break; }
        }
        let switches = 0, prev = null;
        for (const x of trace.filter(x => x.t >= ld.t - 600 && x.t <= ld.t)) {
            if (x.locked !== null && prev !== null && x.locked !== prev) switches++;
            if (x.locked !== null) prev = x.locked;
        }
        const firstLock = trace.find(x => x.t >= ld.t - 600 && x.t <= ld.t && x.locked === ld.field);
        res.landings.push({
            flight: flight.name, field: ld.field, t: ld.t,
            correct_3min: correct,
            locked_1nm: at1 !== null && at1.locked === ld.field,
            lock_lead_s: firstLock ? Math.round(ld.t - firstLock.t) : null,
            switches_10min: switches,
            end_true: ld.end, end_est: at1 ? at1.end : null, end_source: at1 ? at1.endSource : null,
            side_true: ld.side, side_est: at1 ? at1.side : null, side_source: at1 ? at1.sideSource : null,
            leg_1nm: at1 ? at1.leg : null,
            end_at_lock: firstLock ? firstLock.end : null, end_source_at_lock: firstLock ? firstLock.endSource : null
        });
    }
    for (const ng of flight.slowdowns || []) {
        const x = trace.reduce((a, b) => Math.abs(b.t - ng.t) < Math.abs(a.t - ng.t) ? b : a, trace[0]);
        res.negatives.push({ flight: flight.name, field: ng.field, aal: ng.aal, locked: x.locked,
            landing_lock: x.locked !== null && (x.legNow === "FINAL" || x.legNow === "SHORT FINAL") });
    }
    return res;
}

function summary(all) {
    const L = all.landings;
    const s = {
        landings: L.length,
        correct90: L.filter(x => x.correct_3min >= 0.9).length,
        correct_mean: L.reduce((a, x) => a + x.correct_3min, 0) / Math.max(1, L.length),
        locked: L.filter(x => x.locked_1nm).length,
        flapping: L.filter(x => x.switches_10min > 1).length,
        switches: L.reduce((a, x) => a + x.switches_10min, 0),
        end_known: L.filter(x => x.end_true !== null).length,
        end_right: L.filter(x => x.end_true !== null && x.end_est === x.end_true).length,
        end_right_at_lock: L.filter(x => x.end_true !== null && x.end_at_lock === x.end_true).length,
        side_known: L.filter(x => x.side_true !== null).length,
        side_right: L.filter(x => x.side_true !== null && x.side_est === x.side_true).length,
        negatives: all.negatives.length,
        negative_locks: all.negatives.filter(x => x.locked !== null).length,
        negative_landing_locks: all.negatives.filter(x => x.landing_lock).length
    };
    return s;
}

function runAll(flights, airfields, fieldsById, windCtor) {
    const all = { landings: [], negatives: [] };
    for (const fl of flights) {
        const r = evaluate(fl, run(fl, airfields, windCtor), fieldsById);
        all.landings.push(...r.landings);
        all.negatives.push(...r.negatives);
    }
    all.summary = summary(all);
    return all;
}

function objective(s) {
    // Landings with the field right >= 90 % and locked at 1 NM count most;
    // flapping and a landing lock on a negative cost as much as a miss.
    return s.correct90 * 2 + s.locked * 2 + s.correct_mean - s.flapping * 2 - s.negative_landing_locks * 2;
}

// Coordinate descent: one parameter at a time over its grid, keep the best, two rounds.
const GRID = {
    "w.circuit": [1, 2, 3, 4, 6], "w.height": [0, 0.5, 1, 2], "w.closure": [0, 0.5, 1, 2],
    "w.descent": [0, 0.5, 1], "w.slowing": [0, 0.5, 1], "w.proximity": [0, 0.5, 1, 2],
    "lockScore": [0.35, 0.4, 0.45, 0.5, 0.55, 0.6], "lockTime": [5, 10, 15, 20, 30],
    "switchMargin": [0.05, 0.1, 0.15, 0.2, 0.3], "switchTime": [10, 20, 30, 45, 60],
    "offsetSigma": [0.3, 0.5, 0.8, 2], "otherSide": [0.3, 0.6, 1]
};

function current(key) {
    return key.startsWith("w.") ? pe.PATTERN_W[key.slice(2)] : pe.PATTERN_TUNE[key];
}

function tune(flights, airfields, fieldsById, windCtor, rounds) {
    const log = [];
    let base = runAll(flights, airfields, fieldsById, windCtor).summary;
    let bestObj = objective(base);
    log.push({ start: Object.keys(GRID).map(k => k + "=" + current(k)), obj: bestObj, summary: base });
    for (let r = 0; r < rounds; r++) {
        for (const key of Object.keys(GRID)) {
            const keep = current(key);
            let bestV = keep;
            for (const v of GRID[key]) {
                if (v === keep) continue;
                apply(key + "=" + v);
                const s = runAll(flights, airfields, fieldsById, windCtor).summary;
                const o = objective(s);
                if (o > bestObj + 1e-9) {
                    bestObj = o; bestV = v; base = s;
                }
            }
            apply(key + "=" + bestV);
            if (bestV !== keep) log.push({ round: r, set: key + "=" + bestV, obj: bestObj, summary: base });
        }
    }
    return { final: Object.keys(GRID).map(k => k + "=" + current(k)), obj: bestObj, summary: base, steps: log };
}

function main() {
    const a = parseArgs(process.argv.slice(2));
    const airfields = JSON.parse(fs.readFileSync(a.airfields, "utf8"));
    const fieldsById = {};
    for (const f of airfields) fieldsById[f.ident || f.gps_code] = f;
    a.set.forEach(apply);
    if (a.patterns) LAYERS.patterns = JSON.parse(fs.readFileSync(a.patterns, "utf8"));
    if (a.learned) LAYERS.learned = JSON.parse(fs.readFileSync(a.learned, "utf8"));
    let windCtor = null;
    if (a.wind) windCtor = require(path.resolve(a.wind)).WindEstimator;
    const flights = a.files.map(f => JSON.parse(fs.readFileSync(f, "utf8")));
    if (a.tune) {
        process.stdout.write(JSON.stringify(tune(flights, airfields, fieldsById, windCtor, 2), null, 1) + "\n");
        return;
    }
    const all = runAll(flights, airfields, fieldsById, windCtor);
    all.params = { W: pe.PATTERN_W, TUNE: pe.PATTERN_TUNE };
    if (a.json) {
        process.stdout.write(JSON.stringify(all) + "\n");
        return;
    }
    for (const x of all.landings)
        console.log(x.flight, x.field, (x.correct_3min * 100).toFixed(0) + "%", x.locked_1nm ? "locked" : "NOT locked",
            "switches", x.switches_10min, "end", x.end_est, "/", x.end_true, x.end_source,
            "side", x.side_est, "/", x.side_true, x.side_source, "leg", x.leg_1nm);
    console.log(JSON.stringify(all.summary));
}

main();
