# Documentation

Read in this order the first time:

1. [getting-started.md](getting-started.md): run the addon, see the plate, replay flights, install it.
2. [RALT-IF-v1.0.md](RALT-IF-v1.0.md): the keys, commands, callout rules, alerts and configuration.
3. [validation.md](validation.md): what the replay of 35 real flights measured.

Then, as you need them:

| Topic | Page |
|---|---|
| Field, runway end, circuit and leg; `patterns.json` | [pattern-estimator.md](pattern-estimator.md) |
| The code: parts, rules | [architecture.md](architecture.md) |
| The plate | [web-plate.md](web-plate.md) |
| Tests, mock RB-01, bridgectl, replay | [testing.md](testing.md) |
| Install, systemd, configuration, OTA, releases | [packaging.md](packaging.md) |

Background from the RB-01 addon template (examples in the template's keys):

| Topic | Page |
|---|---|
| The parts of an addon and where they live on the RB-01 | [how-addons-work.md](how-addons-work.md) |
| How RB-01's float bridge really behaves | [bridge-float.md](bridge-float.md) |
| Commands that run exactly once; setpoints | [command-response.md](command-response.md) |
| Publishing with the least traffic | [data-optimisation.md](data-optimisation.md) |

The facts about RB-01 in these pages come from the roastbeef source (`main/managementinterface.go`,
`main/bridge.go`, `main/alerts.go`, `web/RB-01/js/main.js`, `web/RB-01/services/servicebridge.js`).
When RB-01 changes, check them there.
