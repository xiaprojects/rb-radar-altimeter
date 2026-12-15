# rb-radar-altimeter, the daemon

asyncio, with `aiohttp` and `websockets` from Debian: no pip, no virtualenv on the RB-01.
Behaviour and keys: [../docs/RALT-IF-v1.0.md](../docs/RALT-IF-v1.0.md). Code layout:
[../docs/architecture.md](../docs/architecture.md).

```bash
make test               # unittest, verbose
make check              # compile + version check + tests (+ node tests): before every commit
make replay             # every flight log of ../../roastbeef/test-data through the real Core
make run                # against tools/mock_bridge.py on 127.0.0.1:8080
sudo make deps install  # on the RB-01
```

Needs Python 3.11 or newer, `python3-aiohttp` and `python3-websockets`. The tests use only the
standard library (`python3 -m unittest`); pytest runs them too.

```
python3 -m rbradaraltimeter [--config FILE] [--bridge URL] [--source S] [--profile P] [--version]
  --config FILE  the configuration (without it the defaults apply: RB-01 on 127.0.0.1)
  --bridge URL   RB-01 base URL for every RB-01 URL: bridge, /alert, /settings, /situation, /status
  --source S     radar, gps_field, gps_grid or sim: overrides sensor.source
  --profile P    the sim profile (circuits, approach, goaround, ...)
```

Run from the checkout against a development RB-01 (or the mock) on another port:

```bash
cd python && python3 -m rbradaraltimeter --config ../config/rb-radar-altimeter.json --bridge http://127.0.0.1:8123
```

| File | Part |
|---|---|
| `__main__.py` | arguments, logging, signals |
| `config.py` | configuration, defaults, validation, `set_bridge_base` |
| `protocol.py` | bridge keys and codes |
| `sources.py` | the height sources: radar (serial, `Driver`/`LineDriver`), gps_field, gps_grid, sim |
| `sim.py` | flight profiles for the sim source and the tests |
| `callouts.py` | the callout engine: no I/O, no clock |
| `core.py` | state, setpoints, commands, validity, offset, rate: no I/O, no clock |
| `publisher.py` | `Policy` (what and when, no I/O) and `Sender` (one merging slot) |
| `alerts.py` | alert types by `Id`, `POST /alert` |
| `rb01.py` | `ws /situation`, `ws /status`, `fetch_json` |
| `bridge.py` | float bridge WebSocket, GET, POST |
| `daemon.py` | the loop that owns Core, Policy and the source |
| `tests/` | unit tests, recorded fixtures, an end-to-end test against `tools/mock_bridge.py` |

Everything runs on one event loop. The radar's serial port is read with `loop.add_reader` on a
non-blocking descriptor, never with a blocking read.

`__version__` in `rbradaraltimeter/__init__.py` must equal `../ota/rbradaraltimeter.version`;
`make check` fails if not.
