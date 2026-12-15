# Installing, packaging and updating

## What gets installed

| What | Where |
|---|---|
| Program | `/opt/addons/rb-radar-altimeter/rbradaraltimeter/` |
| Service | `/lib/systemd/system/rb-radar-altimeter-py.service` |
| Configuration | `/boot/firmware/rb/rb-radar-altimeter.json` |
| Plates | `/opt/stratux/www/RB-01/addons/radaraltimeter.html`, `.css`, `radaraltimetersetup.html`, `.css`, `js/radaraltimeter.js`, `js/radaraltimetersetup.js`, `js/patternestimator.js` |
| Version | `/opt/stratux/rbradaraltimeter.version` |
| Circuits, optional, by hand | `/opt/stratux/www/settings/patterns.json` (L1), `patterns.learned.json` (L2, L3): [pattern-estimator.md](pattern-estimator.md) |

## make install

On the RB-01, from `python/`, with `sudo`:

| Target | Does |
|---|---|
| `make deps` | `apt-get install python3-aiohttp python3-websockets` |
| `make install` | Copies everything above but the circuit files, checks the configuration, enables and starts the service |
| `make uninstall` | Stops and removes everything except the configuration |

## The configuration

`/boot/firmware/rb/rb-radar-altimeter.json` is on the FAT boot partition: a builder can edit it
from any computer with the SD card. `make install` **never overwrites it**. When it exists, the
new default goes next to it as `rb-radar-altimeter.json.new` for comparison.

A key missing from the file keeps its built-in default, so an old file keeps working after an
update that adds settings. The daemon refuses to start on an invalid file and says why:

```
ERROR invalid configuration: callouts.heights_ft: distinct heights in (0, 2500]
```

Every key, with its default, is in `config/rb-radar-altimeter.json`, and its meaning in
[RALT-IF-v1.0.md](RALT-IF-v1.0.md), section 8. The URLs point at `127.0.0.1`: the daemon runs
on the RB-01. `--bridge http://HOST:PORT` points all of them at another RB-01.

## The systemd unit

`User=pi`, `Restart=always`, and a sandbox (`ProtectSystem=strict`, `NoNewPrivileges`...),
loosened for the radar's serial port: `SupplementaryGroups=dialout` and
`PrivateDevices=false`. A sensor on another bus needs its own group (`i2c`, `gpio`).

## OTA package

RB-01 updates addons with a `.tgz` of the installed files, absolute paths, plus the version
file. Build it **on the RB-01**, after `make install`:

```bash
cd ota && ./create_ota_package.sh
# rbradaraltimeter-0.1.0-20261215.tgz
```

It holds the service, `/opt/addons/rb-radar-altimeter`, the two plates' seven files and
`/opt/stratux/rbradaraltimeter.version`. Not the configuration, nor the circuit files: an update
must never overwrite the builder's settings.

The same package can be built on any Linux computer, without installing anything:
`ota/build_release.sh [OUTDIR]` stages the files where `make install` puts them, under a
temporary root, and runs `create_ota_package.sh` on that tree (`OTA_ROOT`). Files are owned by
root. When you change the `install` target of `python/Makefile`, change `build_release.sh` with
it.

## CI

`.github/workflows/ci.yml` runs on every push to `main` and every pull request:

| Job | Does |
|---|---|
| Python, system | `make check` with Ubuntu's `python3`, `python3-aiohttp`, `python3-websockets` (no pip, as on the RB-01), and the node tests |
| Python 3.11 | `make check` on the oldest supported Python |
| OTA package | the `.tgz`, built with `build_release.sh`, uploaded as a workflow artifact |

CI has no flight logs: the replay ([validation.md](validation.md)) is run by hand.

## Releasing a version

1. Raise `ota/rbradaraltimeter.version` (`MAJOR.MINOR.PATCH`) and `__version__` in
   `python/rbradaraltimeter/__init__.py` with it (`make check` fails if they differ).
2. A change to the bridge keys is a new interface document (`RALT-IF-v1.1.md`), never an edit of
   the old one: the plate and the daemon may be updated at different times. Add keys rather than
   change the meaning of existing ones.
3. Note it in `CHANGELOG.md` under `## MAJOR.MINOR.PATCH (date)`.
4. Commit, then tag and push: `git tag v0.1.0 && git push origin v0.1.0`.

`.github/workflows/release.yml` then checks that the tag matches the version file, runs
`make check`, builds the OTA package and a `SHA256SUMS`, and opens a **draft** GitHub release
with the `CHANGELOG.md` section as notes. Read it, then publish it by hand.
