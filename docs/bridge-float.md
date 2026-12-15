# RB-01's float bridge, as it really behaves

> **Background from the RB-01 addon template** this addon was built from. The examples use the
> template's simulated temperature (`raltvalue`, `raltpeak`, RESETPEAK, GETSAMPLES) and its Go
> flavour, which this repository does not have. This addon's keys, commands and publish policy
> are in [RALT-IF-v1.0.md](RALT-IF-v1.0.md); its code is `python/rbradaraltimeter/`.

The float bridge is how an addon and RB-01 talk. It is small and it has quirks, and every
rule in [data-optimisation.md](data-optimisation.md) and [command-response.md](command-response.md)
comes from one of them. This page states them, with the roastbeef source each one comes from,
so you can check them yourself when RB-01 changes.

Source: `roastbeef/main/managementinterface.go` (`handleBridgeFloatSetRequest`,
`handleBridgeFloatWS`), `roastbeef/main/bridge.go` (`setFloats`), `roastbeef/main/uibroadcast.go`,
`roastbeef/web/RB-01/services/servicebridge.js`.

## Endpoints

| Endpoint | What it does |
|---|---|
| `POST /bridge/float` | Stores the numbers in the body. If any value changed, sends the whole map to every WebSocket client. |
| `GET /bridge/float` | Returns the whole map. |
| `ws://<rb01>/bridge/float/ws` | Pushes the whole map after every POST that changed a value. |

On the RB-01 itself the host is `192.168.10.1` (or `localhost` from a daemon on the same Pi);
port 80.

## The facts

**1. Numbers only, all or nothing.** The POST body is decoded into `map[string]float32`. One
string, boolean, `null`, array or object, and the whole POST is lost. RB-01 answers 200 anyway
and writes `handleBridgeFloatSetRequest:error: ...` to its log. Your daemon cannot tell. So
check every value before you post it: the addon refuses NaN and infinity in `Bridge.post`.

**2. Every value is a float32.** 20.1 is stored as 20.100000381..., and an integer above
16 777 216 (2^24) loses its last digits. Send integers in a scaled unit (tenths, kHz) when you
need exact values or comparisons.

**3. Values live in memory, forever.** Nothing expires. A daemon that died leaves its last
values on the bridge, so the bridge alone cannot tell a quiet addon from a dead one: publish a
keepalive counter ([RALT-IF](RALT-IF-v1.0.md) section 4.2). Everything is lost when RB-01
restarts, so republish your state periodically.

**4. Only changes are broadcast.** `setFloats` compares each value with the one stored. If none
changed, nothing is sent and nothing is logged. Posting the same payload again costs one HTTP
request and nothing else.

**5. A change sends the WHOLE map, to EVERY client.** Not the keys you posted: all keys of all
addons, to every open `/bridge/float/ws` (every RB-01 screen, every addon daemon). A noisy
addon makes every other addon and every display parse the whole map, many times a second.

**6. Every changed value is logged.** With the flight log on, each changed key is a row in the
`bridgefloat` table of the SQLite flight log (`logBridgeFloat`). A value that flickers fills
the SD card.

**7. The WebSocket says nothing on connect.** A client connecting sees nothing until somebody
changes a value. Read the current state with `GET /bridge/float` right after connecting:
connect first, then GET, so a change between the two is not missed.

**8. The WebSocket only pushes.** RB-01 never reads from it. Writes go through POST.

**9. No ping, no pong, no close frame.** Do not turn on your WebSocket library's ping: there
is no pong, so it would drop a healthy link on a timer. Use TCP keepalive to notice a peer that
disappeared (the addon sets 10 s idle, 5 s interval, 3 probes).

**10. Your own posts come back to you.** Your daemon is a WebSocket client too: every frame
holds the keys you posted. Ignore what you do not consume.

**11. Keys are global.** One flat map for everybody. Prefix every key with your addon's name.

**12. Some keys mean something to RB-01.** `ias_mps` feeds the indicated airspeed;
`sdrradio*`, `vor*`, `gs*` belong to the radio and VOR addons. Do not reuse them.

## In the browser

RB-01's `BridgeService` (`services/servicebridge.js`) keeps one WebSocket open for all pages
and re-dispatches every frame as a DOM event:

```js
addEventListener("BridgeUpdated", function (event) {
    var frame = event.detail;   // the whole map
});
```

A plate posts with `$http.post("/bridge/float", JSON.stringify({...}))`. Fact 7 applies to a
plate too: a plate that opens gets nothing until the next change, so it GETs `/bridge/float`
on entry ([web-plate.md](web-plate.md)).

## Try it

```bash
curl -X POST http://192.168.10.1/bridge/float -d '{"myaddontest":1}'
curl http://192.168.10.1/bridge/float
curl -X POST http://192.168.10.1/bridge/float -d '{"myaddontest":"1"}'   # dropped: a string
```

`tools/mock_bridge.py` behaves the same way on your computer ([testing.md](testing.md)).
