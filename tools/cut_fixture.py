#!/usr/bin/env python3
"""Cut a few minutes of a recorded flight into a small CSV fixture for the
unit tests, with the airfields within 5 NM of it in a JSON beside it.

    python3 tools/cut_fixture.py 20261121104724 --from 490 --to 1010 python/tests/fixtures/aerobatics
    python3 tools/cut_fixture.py 20261206142449 --landing --before 300 python/tests/fixtures/approach

--from/--to are seconds from the first row; --landing cuts the `--before`
seconds before the first landing and 30 s after it. Writes OUT.csv (the
mySituation columns of flightdata.SITUATION_COLUMNS) and OUT.fields.json.
"""

import argparse
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flightdata import (  # noqa: E402
    DEFAULT_ROASTBEEF, NM_M, SITUATION_COLUMNS, find_landings, find_logs, load_airfields, load_flight,
)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("flight")
    ap.add_argument("out")
    ap.add_argument("--from", dest="t_from", type=float, default=0)
    ap.add_argument("--to", dest="t_to", type=float, default=1e9)
    ap.add_argument("--landing", action="store_true")
    ap.add_argument("--before", type=float, default=300)
    ap.add_argument("--roastbeef", default=DEFAULT_ROASTBEEF)
    args = ap.parse_args()
    path = next(f for f in find_logs(args.roastbeef) if args.flight in os.path.basename(f))
    rows = load_flight(path)["rows"]
    field_rows, airfields = load_airfields(args.roastbeef)
    if args.landing:
        ld = find_landings(rows, airfields)[0][0]
        a, b = ld["t"] - args.before, ld["t"] + 30
    else:
        a, b = rows[0]["t"] + args.t_from, rows[0]["t"] + args.t_to
    cut = [r for r in rows if a <= r["t"] <= b]
    cols = ["t"] + SITUATION_COLUMNS
    with open(args.out + ".csv", "w", newline="", encoding="utf-8") as f:
        f.write(f"# {os.path.basename(path)}, {len(cut)} rows\n")
        w = csv.writer(f)
        w.writerow(cols)
        for r in cut:
            w.writerow([("" if r.get(c) is None else round(r[c], 7)) for c in cols])
    idents = set()
    for r in cut[::10]:
        idents |= {row[0] for _, row in airfields.within(r["GPSLatitude"], r["GPSLongitude"], 5 * NM_M)}
    fields = [r for r in field_rows if (r.get("ident") or r.get("gps_code")) in idents]
    with open(args.out + ".fields.json", "w", encoding="utf-8") as f:
        json.dump(fields, f, indent=0)
    print(f"{args.out}.csv: {len(cut)} rows; {len(fields)} fields")
    return 0


if __name__ == "__main__":
    sys.exit(main())
