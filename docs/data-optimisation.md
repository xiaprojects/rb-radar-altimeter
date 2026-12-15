# Sending as little as possible

> **Background from the RB-01 addon template** this addon was built from. The examples use the
> template's simulated temperature (`raltvalue`, `raltpeak`, RESETPEAK, GETSAMPLES) and its Go
> flavour, which this repository does not have. This addon's keys, commands and publish policy
> are in [RALT-IF-v1.0.md](RALT-IF-v1.0.md); its code is `python/rbradaraltimeter/`.

RB-01 is a Raspberry Pi running the avionics display, the traffic receivers and every addon at
once. The float bridge is shared by all of them, and it is expensive in a way that is easy to
miss: **each POST that changes a value makes RB-01 send the whole map, every addon's keys, to
every WebSocket client, and write the change to the flight log** ([bridge-float.md](bridge-float.md),
facts 5 and 6).

An addon that posts a noisy sensor 10 times a second therefore makes every display and every
other addon parse the whole map 10 times a second, and adds 36 000 rows an hour to the flight
log. The template shows how to avoid that. The rules below are in
`python/rbradaraltimeter/publisher.py`, which are written to be copied.

## The measurement

The template's simulated sensor: 20 °C ± 5 °C over a minute, ±0.3 °C of noise, read 10 times a
second. One minute of the Go daemon against `tools/mock_bridge.py`:

| | POSTs per minute | Rows in the flight log |
|---|---|---|
| Post every reading | 600 | up to 600 per key |
| **The template** | **46** (12 keepalives, 34 value updates) | 46 |

92 % fewer broadcasts, and the value shown is never more than 0.5 °C or 5 s off. Run it
yourself: `make run` and watch the "last minute" line in the log, or
`curl http://127.0.0.1:8080/mock/stats`.

## The rules

### 1. Post only what changed

Keep a copy of what you last sent (`Policy.sent`). Post only the keys whose value differs. A
key whose value did not change costs nothing on RB-01, but it still costs an HTTP request and
JSON on both sides.

### 2. One POST per moment, not one per key

When several keys change together, post them together. Three POSTs make three broadcasts of the
whole map; one POST makes one. The template's status, response and piggybacked keys always
share a POST.

### 3. Split state from meters

| | State keys | Meter keys |
|---|---|---|
| Examples | status, mode, fault bits, enable in force, frequency in use | temperature, signal level, voltage |
| Changes | rarely, and every change matters | all the time, mostly noise |
| Policy | send **at once** | send **rate limited, after a real move** |
| Template | `raltstatus`, `raltenableactive` | `raltvalue`, `raltpeak` |

A pilot must see "FAULT" now. Nobody needs the third decimal of a temperature.

### 4. Deadband against what was sent

Send a meter only when it moved by `value_deadband` from **the last value sent**, not from the
last reading. Compared with the last reading, a slow drift of 0.1 per reading would never be
sent at all. Compared with what was sent, it goes out every 0.5 °C, so the error is bounded by
the deadband.

Pick the deadband from what the screen shows: if the plate shows one decimal, a deadband under
0.1 sends changes nobody sees. Pick it above the sensor's noise, or the noise is what you send.

### 5. Rate limit the meters

Even past the deadband, send a meter at most every `value_period_s` (0.5 s). A display refreshes
nothing useful faster for a number a human reads. Use a shorter period only for what moves
fast and drives something visual (an attitude, a needle), and then think about the cost for
every other client.

### 6. Piggyback

When a POST goes out anyway (a state change, a command response), add every meter that changed
at all, even under the deadband. The broadcast happens regardless, so the extra keys are free,
and the screen gets the exact value.

### 7. Quantise and use integers

Round to the resolution you display, and send an integer in a scaled unit (`raltvalue` 205 for
20.5 °C, a frequency in kHz). A float32 cannot hold 20.1 exactly, and an exact integer makes
"did it change?" a plain comparison on both sides. Keep integers within 16 777 216 (2^24): above
that a float32 loses digits.

### 8. A keepalive, not a stream

Every `keepalive_s` (5 s) post the whole payload plus a counter (`raltalive` + 1). This:

- rebuilds your keys after RB-01 restarts, since its map lives in memory;
- corrects any value the deadband held back;
- lets the plate tell a live addon from a dead one (the counter stops).

It costs one broadcast every 5 s. Do not repeat the payload without the counter: an unchanged
payload is not broadcast (fact 4), so it would rebuild the map but tell no client you are alive.

### 9. Query, do not stream, what is rarely needed

The number of samples taken is interesting once in a while and changes 10 times a second.
Streaming it would cost a broadcast per reading. The template makes it a command
(GETSAMPLES): zero cost until somebody asks. Diagnostics, counters, versions and calibration
data belong in commands.

### 10. Few, short keys

Every broadcast carries every key of every addon. Each key you add is paid in every frame to
every client, forever. Twelve keys and a five-letter prefix is the template's budget. Merge
flags into one bit mask (`sdrradiofault` in rb-sdr-radio does this) rather than adding a key per
flag.

### 11. One slot, never a queue

The sender holds one pending payload. A new one merges into it, newest value wins, so a slow or
unreachable RB-01 never makes stale values pile up and arrive in a burst later. A failed POST
goes back into the slot under anything newer, and the next payload is a full one
(`ForceFull`), so nothing is lost for long.

### 12. Stay quiet when there is nothing to say

No reading, no change: no POST. A stopped addon publishes its status once and then only its
keepalive.

## Tuning

| Setting | Default | Raise it when | Lower it when |
|---|---|---|---|
| `publish.value_deadband` | 5 (0.5 °C) | the noise gets through | the screen shows resolution you are not sending |
| `publish.value_period_s` | 0.5 | there are many clients or many addons | the value drives fast graphics |
| `publish.keepalive_s` | 5 | never above 10: the plate's liveness timeout is 3 keepalives | you need dead addons detected faster |
| `sensor.period_s` | 0.1 | the source is slow or costly to read | you need to catch fast changes; it does not change the bridge traffic |

Reading faster does not cost bridge traffic: the publisher decides what goes out. Read as
fast as the physics needs, publish as slowly as the pilot can bear.
