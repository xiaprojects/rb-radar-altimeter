# rb-radar-altimeter: height callouts

A Python addon for RB-01, with a page for the display. Experimental: the sensor model is not chosen, and the heights come from GPS
until then. Guides: `AGENTS.md`, `docs/getting-started.md`, `docs/testing.md`.

This repository owns this page: update it in the same pull request as the change that makes it wrong. The steps and rules
common to all projects are in the [RB-Avionics tutorial](https://github.com/xiaprojects/rb-platform/blob/main/docs/tutorial/README.md).

## Development box

**Needs:** Python 3.11 or later with aiohttp and websockets, Node 18 or later.

```bash
sudo apt install python3-aiohttp python3-websockets nodejs
cd python && make check            # compile, version, unit tests, page tests: as GitHub does
```

**Against a fake RB-01**, from the root, in three terminals:

```bash
python3 tools/mock_bridge.py
cd python && python3 -m rbradaraltimeter --bridge http://127.0.0.1:8080 --source sim --profile circuits
python3 tools/bridgectl.py watch ralt
```

`curl http://127.0.0.1:8080/mock/alerts` shows the callouts. With `--hmi ../roastbeef --add-ralt-rows` the mock also shows
the page in the real display.

**You changed a callout rule or the estimator:** replay recorded flights, and put the numbers in `docs/validation.md`:

```bash
python3 tools/replay_sqlite.py --rate 10 --patterns
```

The flight logs are not public. Without them, say so in the pull request: the owner runs the replay.

## Bench

**Needs:** a Raspberry Pi with RB-01 and sound.

1. Install, from your computer:

   ```bash
   rsync -a --exclude .git ./ pi@192.168.10.1:rb-radar-altimeter/
   ssh pi@192.168.10.1 'cd rb-radar-altimeter/python && sudo make deps install'
   ```

2. ADDONS, radaraltimetersetup, TEST VOICE: one callout, on the display and in the headset. Measure the delay.
3. `sudo systemctl stop rb-radar-altimeter-py`: the page says STOPPED at once. `kill -9`: NO DATA after 15 seconds.
4. With a sensor: look at its raw output, set the driver in `/boot/firmware/rb/rb-radar-altimeter.json`, and compare with a
   tape measure at five heights, over concrete and over grass.
5. Cover or unplug the sensor: no height, and no callout.

## Flight

1. The callouts are not used to land. The pilot lands by eye and by the altimeter.
2. A low pass, then a normal approach, then three more landings on a field in the database. A second person writes which calls came,
   and when.
3. One flight without a landing, with slow flight and turns: no callout at all is the result to look for.
4. Compare the recorded heights with the field elevation, and count missing, late and false calls.

## Watch out

- A callout is on time or not made at all.
- Do not tune the engine to hide a limit of GPS.
- `ota/build_release.sh` repeats the `install` rule of the Makefile: change both.
