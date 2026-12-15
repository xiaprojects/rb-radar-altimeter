# How addons work on the RB-01

> **Background from the RB-01 addon template** this addon was built from. The examples use the
> template's simulated temperature (`raltvalue`, `raltpeak`, RESETPEAK, GETSAMPLES) and its Go
> flavour, which this repository does not have. This addon's keys, commands and publish policy
> are in [RALT-IF-v1.0.md](RALT-IF-v1.0.md); its code is `python/rbradaraltimeter/`.

An RB-01 addon adds a function to the display without changing RB-01's own software
(roastbeef). It has two halves, and either can exist alone:

| Half | What | Where it lives on the RB-01 | Who loads it |
|---|---|---|---|
| **Daemon** | Your program: reads hardware, computes, controls | `/opt/addons/<addon>/` + a systemd service | systemd, at boot |
| **Plate** | A page of the RB-01 HMI: HTML, JavaScript, CSS | `/opt/stratux/www/RB-01/addons/` | RB-01's HMI, at boot |

They talk through RB-01's **float bridge**, a shared map of numbers with a REST and a WebSocket
side ([bridge-float.md](bridge-float.md)). The daemon never talks to the plate directly, and
neither needs to know where the other runs.

```
┌──────────── RB-01 (Raspberry Pi) ────────────────────────────────────┐
│                                                                      │
│  Chromium: RB-01 HMI  /RB-01/                                        │
│   └─ your plate  #/addons/<name>  ◄── BridgeUpdated events           │
│          │  $http.post("/bridge/float")          ▲                   │
│          ▼                                       │                   │
│  stratux daemon (roastbeef)  :80                 │                   │
│   ├─ POST/GET /bridge/float ─────► float map ────┤ /bridge/float/ws  │
│   ├─ GET /addons  (lists the plates)             │                   │
│   └─ POST /alert  (raise an alert)               ▼                   │
│                                                                      │
│  your daemon  (systemd: /opt/addons/<addon>/...)                     │
│   ├─ ws://localhost/bridge/float/ws   (reads)                        │
│   └─ POST http://localhost/bridge/float  (writes)                    │
└──────────────────────────────────────────────────────────────────────┘
```

## The plate

At boot the HMI calls `GET /addons`. RB-01 answers one entry per `*.html` file in
`/opt/stratux/www/RB-01/addons/` (`handleAddonsGet` in `roastbeef/main/managementinterface.go`):

```json
{"name": "radaraltimeter", "js": "addons/js/radaraltimeter.js", "hash": "/addons/radaraltimeter",
 "html": "addons/radaraltimeter.html", "controller": "RadaraltimeterCtrl"}
```

For each entry `web/RB-01/js/main.js` loads `addons/<name>.css` and `addons/js/<name>.js`,
registers the controller `<Name>Ctrl` and a route `#/addons/<name>`. The plate then appears in
the ADDONS list of the HMI.

So an addon's plate is three files with one name:

| File | Installed to |
|---|---|
| `<name>.html` | `/opt/stratux/www/RB-01/addons/<name>.html` |
| `<name>.css` | `/opt/stratux/www/RB-01/addons/<name>.css` (ship it even empty, or every boot logs a 404) |
| `<name>.js` | `/opt/stratux/www/RB-01/addons/js/<name>.js`, defining the global function `<Name>Ctrl` |

**The name must be a JavaScript identifier**: letters and digits, starting with a letter, no
`-`. `<Name>` is `<name>` with the first letter in upper case. That is why the template's plate
is `radaraltimeter`, not `rb-radar-altimeter`.

Details, lifecycle and the knob (keypad) are in [web-plate.md](web-plate.md).

## The daemon

Any language, any program, run by systemd. It needs nothing from RB-01 but HTTP:

- reads the bridge from `ws://<rb01>/bridge/float/ws` (and `GET /bridge/float` on connect);
- writes with `POST /bridge/float`;
- may raise RB-01 alerts with `POST /alert` (see rb-sdr-radio's interface document for an example).

By convention:

| What | Where |
|---|---|
| Program | `/opt/addons/<addon>/` (`bin/` for a binary, the package for Python) |
| Configuration | `/boot/firmware/rb/<addon>.json`: on the FAT boot partition, so it can be edited from any computer by taking out the SD card |
| Service | `/lib/systemd/system/<addon>.service`, `User=pi` |
| Version | `/opt/stratux/<package>.version`, read by the OTA |
| Logs | journald: `journalctl -u <addon> -f` |

The daemon talks to `192.168.10.1` (RB-01's address on its own Wi-Fi), so the same daemon can
run on the RB-01 or on any other device on that network, a microcontroller included: an
external airspeed board feeds RB-01 by posting `ias_mps` to the same bridge.

## Existing addons to learn from

| Addon | Daemon | Plate | Shows |
|---|---|---|---|
| example (in roastbeef) | none | `addons/example.*` | The smallest plate: listens to `BridgeUpdated` |
| rb-sdr-radio | Python | radio plate in roastbeef | Setpoints, status keys, fault bit mask, alerts, resource rules |
| rb-vor | Python | `addons/vor.*` | Setpoints, high-rate meters, versioned interface documents |
| rb-ems-go | Go | EMS plates in roastbeef | Several small Go daemons, one systemd service each, cross-compiled for arm64; they use the dedicated `/setEMS` endpoint and `/alert` rather than the bridge |

This template takes the patterns they share and adds the two that none of them has in a
reusable form: command-response with a sequence number, and a publisher that minimises
traffic.

## Where next

1. [getting-started.md](getting-started.md): run the template, then make it yours.
2. [RALT-IF-v1.0.md](RALT-IF-v1.0.md): the contract, as a model for yours.
3. [command-response.md](command-response.md) and [data-optimisation.md](data-optimisation.md):
   the two patterns.
