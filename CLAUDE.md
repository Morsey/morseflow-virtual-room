# Virtual Room and Room Monitor

Tools for developing and monitoring an escape room (The Curse of Mount Clifton Manor, `cmcm`) without being in the room. The full design is in `docs/virtual-room-device-spec.md`. Read the relevant section of it before changing anything, and treat it as the source of truth. If the code and the spec disagree, stop and ask.

## What this repo contains

1. **Virtual room** (Python): a launcher that runs the real, unmodified Morseboard firmware from the `morseFlow` repo on macOS, one process per board, using fake hardware modules, against a local Mosquitto broker.
2. **Room monitor** (Python): a separate read-only process that shows either room (virtual or real, chosen by broker) and can send output commands. It never simulates inputs.
3. **Control panel** (web page): the only place inputs (RFID, switches, dial, books, ToF) are simulated. It also shows what each output is driven to, with a firing log. Virtual room only.

Game and puzzle logic does NOT belong in this repo. It lives in Node-RED.

## Hard rules

- **Never connect a virtual board to the real broker.** The launcher must force `MQTT_HOST` to `localhost` and refuse to start unless the broker address is loopback (spec 2.1). Virtual boards share the real board IDs, so a leak would knock real boards offline. Do not weaken or bypass this check.
- **Never modify the `morseFlow` firmware repo.** It is a read-only reference, located by path outside this repo. All adaptation happens in the shim modules and the launcher.
- **The monitor never publishes to a board's `status`, `state` or `event` topics, and never to the `morseflow-sim/` namespace.** Its commands go behind an "armed" toggle (off by default, re-disarms after 5 minutes).
- Do not add features, dependencies or refactors that were not asked for. Do not fix the known firmware MQTT problems (spec 4.4): they are parked on purpose and the virtual room must reproduce them.

## How to work

- Ask for a plan first and wait for approval on anything larger than a small change.
- One small task at a time, on its own branch. Keep changes small enough to read in a few minutes. If a diff is getting large, stop and say so.
- Write tests with the code, run them before saying a task is finished, and report exactly what you ran and what passed or failed. Say plainly if you could not test something.
- Keep functions short and add comments that explain why. The owner is a competent programmer but not a professional developer, so prefer plain, readable code over clever code.
- Mark anything uncertain about firmware behaviour as uncertain, and check it against the firmware source in `morseFlow/firmware/morseboard/` instead of assuming.

## Status file

At the end of each task, update `docs/STATUS.md`. If a decision changes the design, record it in `docs/STATUS.md` under "Decisions since the spec", and do not edit the spec unless I ask.

## Layout

```
docs/virtual-room-device-spec.md   design spec (source of truth)
docs/STATUS.md                     progress, open questions, decisions
virtualroom/shims/                 fake hardware modules
virtualroom/launcher/              runs one process per board; sim channel; output watching
virtualroom/localweb.py            shared base for the two web servers
monitor/                           room monitor
panel/                             control panel web page
drift/                             firmware drift check
room, roomctl/                     starts and stops everything
tests/
exclusions.yaml                    firmware features deliberately not represented
requirements.txt
run/                               board working files (not in git)
```

## Running and testing

```
./room start | stop | status               everything, in the background
.venv/bin/python -m virtualroom.launcher   the virtual boards
.venv/bin/python -m panel                  control panel, http://127.0.0.1:8765
.venv/bin/python -m monitor                room monitor, http://127.0.0.1:8766
.venv/bin/python -m drift                  after firmware changes
.venv/bin/python -m pytest -p no:cacheprovider
```

Tests need pytest and `requirements.txt` in `.venv`, Mosquitto, and MorseFlow beside this repo. Load firmware files only in ways that write nothing into MorseFlow.

## Environment

- macOS, Python 3.11 or newer, Mosquitto from Homebrew listening on localhost only.
- Virtual broker: `localhost`. Real broker (monitor only): `cmcm.local`, or `cmcm` over Tailscale.
- MQTT topics: `morseflow/prodigy/cmcm/<board_id>/...` for devices, `morseflow-sim/prodigy/cmcm/<board_id>/...` for simulator control.
