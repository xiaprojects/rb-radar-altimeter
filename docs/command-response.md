# Command-response on the float bridge

> **Background from the RB-01 addon template** this addon was built from. The examples use the
> template's simulated temperature (`raltvalue`, `raltpeak`, RESETPEAK, GETSAMPLES) and its Go
> flavour, which this repository does not have. This addon's keys, commands and publish policy
> are in [RALT-IF-v1.0.md](RALT-IF-v1.0.md); its code is `python/rbradaraltimeter/`.

The float bridge has no requests and no replies: it is a shared map of numbers that tells
everybody when something changed. This page is how the template builds reliable commands on
top of it. Use the same scheme in your addon; only the key names change.

## Two kinds of input

Decide for each input which kind it is. It is the most important design decision of an addon.

| | Setpoint (level) | Command (edge) |
|---|---|---|
| Is | a state: "the pump should be on" | an event: "reset the peak" |
| Repeated | harmless, nothing happens | must run again |
| After an addon restart | applied again, correctly | must NOT run again |
| Template | `raltenable` | `raltcmd` + `raltarg` + `raltseq` |
| Answer | a status key showing the state in force (`raltenableactive`) | `raltack` + `raltrc` + `raltret` |

**Prefer setpoints.** A frequency, a mode, a threshold, an on/off: all setpoints. They survive
restarts on both sides, need no answer and cannot run twice. Use a command only for what is
really an event: reset, calibrate now, start a test, read something on demand.

## Why a sequence number

The bridge broadcasts only changes (fact 4 in [bridge-float.md](bridge-float.md)). Post
`{"raltcmd": 2}` twice and the second POST changes nothing, so the addon never hears it. And
every frame carries the whole map (fact 5), so the addon sees `raltcmd` 2 again each time *any*
addon changes *any* key.

`raltseq` solves both: the client puts a new number in every command, and the addon acts when
`raltseq` differs from the last one it handled, never otherwise.

## The exchange

```mermaid
sequenceDiagram
    participant P as Plate (browser)
    participant B as RB-01 bridge
    participant A as Addon daemon
    Note over P: seq = max(raltseq, raltack) + 1
    P->>B: POST {raltcmd:2, raltarg:0, raltseq:8}
    B-->>A: WS frame (whole map, raltseq 8)
    B-->>P: WS frame (whole map, raltseq 8)
    Note over A: 8 != last seq: execute, last seq = 8
    A->>B: POST {raltack:8, raltrc:0, raltret:251, raltpeak:240}
    B-->>P: WS frame (raltack 8)
    Note over P: raltack == 8: read raltrc, raltret from this frame
    B-->>A: WS frame (raltack 8, raltseq still 8)
    Note over A: 8 == last seq: ignore
```

### Client side (the plate, `bridgectl.py cmd`)

1. Know the bridge: read `raltseq` and `raltack` from the latest frame, or `GET /bridge/float`.
   Subscribe to the WebSocket **before** posting, or a fast answer is missed.
2. `seq = max(raltseq, raltack) % 65535 + 1`.
3. Post `raltcmd`, `raltarg` and `raltseq` in **one** POST. Three POSTs would give three frames,
   and the addon could act on the new `raltseq` with the old `raltcmd`.
4. Wait for a frame where `round(raltack) == seq`. Read `raltrc` and `raltret` **from that frame**.
5. No such frame within 2 s: report "no response". Do not resend automatically; the addon may
   have executed it and only the answer was lost.
6. `raltrc` 3 (STALE) for your own pending command: resend it **once** with a new `seq` (see below).
7. One command at a time per client. `raltack` holds one answer.

### Addon side (`Core.on_frame` / `Core.OnFrame`)

1. For every frame, read `raltseq`, rounded (a float32 7 may arrive as 6.9999995). Absent, 0,
   or equal to the last handled: stop here.
2. Remember it as handled **before** executing, so a crash in the command cannot loop.
3. Execute with `raltcmd` and `raltarg` from the **same frame**.
4. Post `raltack` = seq, `raltrc`, `raltret`, plus the status keys the command changed, in one POST.
5. Validate the argument and answer BADARG rather than clamping silently.

## Stale commands

When the addon starts, or its WebSocket reconnects, it reads the whole map with GET (fact 7).
It may find a `raltseq` it never handled. That command was sent while the addon could not see
it: seconds ago, or an hour ago, before a crash. The bridge holds no timestamps, so the addon
cannot tell.

The rule: **a command found in the GET is never executed.**

- `raltack` already equals `raltseq`: it was answered before. The addon adopts it silently.
- Otherwise: the addon answers `raltrc` 3 (STALE) without executing it, so a waiting client is
  not left hanging.

A client only waits 2 s, so a STALE answer to the client's *own* pending command means the
command is less than 2 s old: it was sent just as the addon connected. Resending it once with a
new `seq` is safe and makes the race invisible to the pilot. The plate and `bridgectl.py` both
do it. An old command found by a restarted addon gets STALE with nobody waiting, and nothing
happens: that is the point.

Why not execute it? Picture "open the valve" or "zero the sensor" running by surprise after a
crash, an hour after the pilot pressed the button.

## Edge cases

| Case | What happens |
|---|---|
| Same command twice | Two `seq` values, executed twice. As intended. |
| Another addon changes a key | The frame repeats our `raltseq`. Equal to the last handled: ignored. |
| Our own response echoes back | Same. |
| Two displays send at once | Both compute the same `seq`: the second POST overwrites the first before the addon reads it, or is seen as already handled. One of them gets no answer and reports it after 2 s. Rare, and visible. |
| Response POST fails | The sender retries it, merged under anything newer. If RB-01 is down for longer than the client waits, the client reports "no response". |
| RB-01 restarts | The map is empty and the next command is `seq` 1 again. The addon's WebSocket drops with RB-01 and reconnects; its GET finds no `raltseq`, so it forgets the last one handled and `seq` 1 runs. Its keepalive rebuilds the status keys within 5 s. |
| `seq` wraps 65535 → 1 | The same rule: different from the last handled, so executed. |

## A long-running command

The template's commands finish in microseconds. If yours takes seconds (a calibration):

- answer at once with `raltrc` 0 meaning "accepted", and report progress and the result in
  status keys (`myaddoncalstate` 0 idle / 1 running / 2 done / 3 failed); or
- answer when finished, and give the client a longer timeout for that command.

Never block the loop that reads the bridge while the command runs: run it in a goroutine or a
thread, and refuse a second one with a "busy" result code while it runs.

## In code

| | Go | Python | Plate |
|---|---|---|---|
| Handle a frame | `core.go` `OnFrame` | `core.py` `on_frame` | `applyFrame` |
| Execute | `core.go` `execute` | `core.py` `_execute` | |
| Send a command | | | `$scope.send` |
| Tests | `core_test.go`, `integration_test.go` | `tests/test_core.py`, `tests/test_integration.py` | `tools/bridgectl.py cmd` |
