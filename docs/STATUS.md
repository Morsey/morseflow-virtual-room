# Status

Last updated: 2026-12-08.

## Done

Merged into `main` (pull requests [1](https://github.com/Morsey/morseflow-virtual-room/pull/1) to [5](https://github.com/Morsey/morseflow-virtual-room/pull/5), then `launcher-control`, `fault-injection`, `control-panel`, `room-monitor`, `monitor-commands`, `monitor-page`, `monitor-switch`, `drift-check`, `docs-tidy`, `room-command`, `output-watch`, `output-channel`, `panel-outputs`, `panel-firing-log` and `docs-outputs` without one):

- Design spec, `docs/virtual-room-device-spec.md` (draft v0.8), project instructions and `.gitignore`.
- Hardware shims (spec 2): `machine` (`Pin`, `Timer`, `I2C`, `UART`, `idle`), the MicroPython tick functions, `neopixel`, `ethernet`, `vl53l0x` and MicroPython-style sockets.
- Launcher for all boards, or the ones named, each running the unmodified `app.main()` in its own process, with the broker safety guard (spec 2.1):
  ```
  python -m virtualroom.launcher
  python -m virtualroom.launcher mb_001 mb_006
  ```
  It always uses the broker on `localhost` (options: `--port`, `--firmware`). Each board keeps its files in `run/<board_id>/`. Ctrl-C stops them all.
- Input defaults at launch (spec 9.3) and the bookshelf wiring model (spec 7.3).
- Changing inputs over MQTT while boards run (spec 9.3): RFID, switches, candles, books, ToF and raw port levels, with `view/inputs` and `_launcher/log`. For example:
  ```
  mosquitto_pub -h localhost -q 1 -t morseflow-sim/prodigy/cmcm/mb-001/in/rfid/3 -m '{"state": "correct"}'
  ```
  The launcher needs the libraries in `requirements.txt`.
- Animated doorknob dial (spec 7.2): `.../mb-006/in/dial` with `angle_degrees` and optional `rate_dps` and `direction`. To solve the combination, first turn away from the start (`ccw` to 330), then send each step with its direction.
- Launcher control (spec 9.3), over `morseflow-sim/prodigy/cmcm/_launcher/cmd`: `start`, `stop`, `restart` and `clear_state` take a board ID; `reload_configs` takes `true`. `_launcher/status` is retained. The launcher keeps running until Ctrl-C.
  ```
  mosquitto_pub -h localhost -q 1 -t morseflow-sim/prodigy/cmcm/_launcher/cmd -m '{"restart": "mb-005"}'
  ```
- Fault injection (spec 9.2 and 9.3), on `morseflow-sim/prodigy/cmcm/<board>/fault/...`: `offline` (`"mode": "crash"` or `"power"`), `network`, `tof/<port>`, `dial` and `stuck/<port>`. For example:
  ```
  mosquitto_pub -h localhost -q 1 -t morseflow-sim/prodigy/cmcm/mb-005/fault/offline -m '{"mode": "power", "enabled": true}'
  ```
  A malformed command needs no fault topic: send bad JSON to the board's own `cmd/` topic.
- Control panel (spec 9.1), a web page that drives the virtual room. With the launcher running, start `python -m panel` and open `http://127.0.0.1:8765` (options: `--port`, `--web-port`, `--firmware`). It has every input except raw pin levels, all the faults, and the launcher controls.
- Room monitor (spec 9.4): `python -m monitor`, or `--profile real` (tries `cmcm.local`, then `cmcm`), then open `http://127.0.0.1:8766`. With `--network` (owner's request, 2026-12-08, for the machine in the room) other devices can open it at `http://<machine name>.local:8766` or its IP address. There is deliberately no password, so anyone on that network can arm it and fire props. A broker login, if ever needed, comes from `MONITOR_MQTT_USERNAME` and `MONITOR_MQTT_PASSWORD`. Its page shows one tile per prop, hiding unconfigured ports, and has a Virtual / Real switch: switching disarms and clears the page, and `--profile` sets just the starting room. It can send output commands once armed (off at startup; disarms after 5 minutes without a command, or if the broker is lost).
- Drift check (spec 10), with `exclusions.yaml`. After refreshing the firmware, run:
  ```
  python -m drift
  ```
  If it reports drift, paste the report to Claude. Once support is added and tested, record the new firmware with `python -m drift --accept`. One test also fails while the firmware has drifted. The record is `drift/supported.json`, made from firmware `12f8244`. The check needs PyYAML (`requirements.txt`).
- One command to run everything: `./room start | stop | status [boards] [monitor] [panel]`. With no part named it acts on all three, which run in the background with logs in `run/room/`. `stop` ends only processes it started; the monitor starts on the virtual room.
- Fired outputs, for testing Node-RED (spec 9.1 and 9.3). Each control panel board card lists its outputs and highlights changes, and a firing log covers the whole room. To watch every firing without the panel:
  ```
  mosquitto_sub -h localhost -v -t 'morseflow-sim/prodigy/cmcm/+/view/fired'
  ```
- This status file and the rule in `CLAUDE.md` to keep it updated.

On branch `mb7-vampire-leds`, not yet committed or merged:

- Firmware `baecd6c`: MB-007 latch lock 8 (port 6) and vampire LEDs (32 NeoPixels, port 7). The lock needed no change.
- The control panel draws the LED strip, and the room monitor has a tile to light the thirds, cycle, rainbow, pulse and turn it off.

## In progress

Nothing. The fired outputs work is finished and closed. It has not yet been used with Node-RED.

All 811 tests passed on the finished code. The output rows and firing log were checked by hand in a browser against temporary boards (mb-002, mb-004, mb-007). The panel and monitor pages have no automated tests: they were checked by hand in a browser against a temporary local broker. The room switch was tried with both profiles pointed at this Mac, so it has not been switched to the real broker in testing here.

One test, `test_boards_can_be_stopped_started_and_restarted`, failed once in a full run and could not be reproduced in 60 repeats; the cause is unknown.

Nothing else from the spec is waiting to be built.

Parked:

- by-room view and the `room` and `position` fields (spec 9.4)

## Open questions

- MicroPython behaviour assumptions, quoted from the commit message of `c99d96a`:
  > The 2**30 tick period and init() clearing an omitted pull are assumed
  > MicroPython behaviour, not verified against the firmware source.
- What does a real ToF sensor report with nothing in range? The virtual one uses 65535, as the spec says. A real board may not (unverified).
- **`cmd/status` drops the MQTT connection (firmware, not listed in spec 4.4).** The command is handled while the socket is non-blocking, so the immediate status publish finds no acknowledgement and raises `expected puback`. The board disconnects cleanly (no Last Will) and reconnects. Seen with QoS 0 and 1 against a local broker; the reconnect took about 3 to 5 seconds. Not observed on real hardware. It affects the monitor's refresh command (spec 9.4). Parked like the other firmware problems: the virtual room reproduces it. Should it be added to spec 4.4?
- Further `socket` assumptions, unverified on real hardware: a non-blocking read returns whatever part of the data has arrived.
- Is timer lateness acceptable for the latch locks in practice? In the throwaway script, MB-003 pulses measured 25.2 to 26.4 ms against its 25 ms cap.
- If the launcher itself is force-killed (`kill -9`), the board processes keep running and must be stopped separately, although the status is cleared. A board frozen by a power fault stays frozen and must be killed.
- If boards were ever split across sites or rooms, only the first room's status would be cleared after a force-kill (MQTT allows one Last Will).
- Should `clear_state` and the status format be added to spec 9.3?
- Nothing stops a second launcher starting the same boards; they would keep disconnecting each other.
- A sim command published as retained while the launcher is running is applied, because the broker does not mark it as retained then. It is rejected the next time a launcher starts.
- If the launcher is force-killed, the retained `view/inputs` messages stay on the broker.
- Dial turns slower than about 30 degrees per second may not register: each change is below the firmware's 1.5 degree deadband (20 failed and 40 worked in a probe).
- Should the dial `direction` field be added to spec 9.3?
- **The clock's reported colour is not the colour shown.** The firmware's `state` gives the port's configured default `color`, not the colour sent with `numbers_on` or `flash_numbers`, so the monitor shows lit numbers in the default colour. This is firmware behaviour, so the real room would look the same.
- Monitor commands sent in quick succession can drop a board's connection (spec 4.4, problem 1). The monitor does not space them out.

## Decisions since the spec

Agreed while building the shims:

- ToF out of range stays 65535, as in the spec, until checked on a real board.
- Late timer pulses are accepted and reported as measured.
- Each fake ToF sensor is identified by its SDA pin. The fake dial answers on any I2C bus.
- `machine.idle()` sleeps 1 ms.
- Every virtual board reports the IP address `127.0.0.1`.
- Malformed audio frames are recorded but not decoded, with no error.
- NeoPixel colours are stored as the firmware writes them, so GRB strips stay reordered.
- The socket shim refuses non-loopback addresses, as a second guard in addition to the launcher check in spec 2.1.
- The socket shim handles the network fault: it drops the connection, so the Last Will appears at once, and refuses reconnection for `duration_ms` (default 10000, at most an hour). A pulled cable is imitated by the power fault.
- Socket writes always send everything, even when non-blocking.
- The launcher has no broker host option. The port and the firmware location can be set, defaulting to 1883 and `../MorseFlow`.
- Each board's working directory is `run/<board_id>/`, ignored by git.
- With no board names, the launcher starts every board. It refuses two boards with the same ID.
- A board that stops unexpectedly is reported but not restarted by itself; the others keep running, and the launcher exits with an error code when it ends.
- Each board process calls `gc.freeze()` after loading, so the firmware's `gc.collect()` on every loop does not use about half a processor core per board.
- `inputs.py` can set every input state now, not only the defaults, for the sim channel to reuse.
- A switch is driven to its inactive level whatever its pull setting.
- The launcher passes sim commands to each board process over private pipes; the firmware's MQTT connection is untouched. The launcher connects to `127.0.0.1`.
- `view/inputs` lists every input the board has. Keys are the port (`"8"`), or port and signal for a dual switch (`"7a"`); candles are under `"candle"`; out of range shows as `"out_of_range"`.
- Raw `in/port` levels are allowed on any port not reserved, and appear under `"port"` until a normal command replaces them.
- Retained sim commands are rejected. Unknown payload keys are rejected.
- The launcher clears the retained views when it stops, and keeps trying if the broker is not running.
- **`_launcher/status` is `{"boards": {"mb-001": {"running": true}, ...}}`**, listing every board config, with `exit_code` after an unexpected stop. It is cleared when the launcher stops or is killed.
- **`{"clear_state": "mb-006"}` is a new `_launcher` command**, not in the spec. It deletes only that board's `doorknob_config.json`, taking effect at its next start.
- The launcher keeps running until Ctrl-C, even with no boards running.
- A restarted board returns to the default inputs.
- Reloading configs leaves running boards alone until restarted. If any config is unusable or two share an ID, the old list is kept.
- **`in/dial` accepts an optional `direction` (`"cw"` or `"ccw"`), which spec 9.3 does not have.** Without it the combination cannot be solved by shortest-way turns to its targets. Directions follow the board's `clockwise_sign`; with none given the dial takes the shortest way, and `cw` for exactly 180 degrees.
- Dial rates above 0 up to 1000 degrees per second are accepted. A new dial command replaces the current turn.
- `view/inputs` shows the dial's current angle, updated about four times a second while it turns.
- Ending a power fault resumes the board without rebooting it, as spec 2.2 says. Use `restart` for a real power cycle.
- Inputs and board faults sent to a powered-off board are rejected.
- Stop, restart or launcher exit ends a frozen board outright. A deliberate crash does not count as an unexpected stop.
- Board faults appear under `"faults"` in `view/inputs`; crash and power appear in `_launcher/status` as `"fault"`.
- Restarting a board clears its faults.
- The control panel is a small Python server and a plain web page, with no new libraries. It listens only on `127.0.0.1`, publishes only sim input, fault and launcher topics (plus a bad message to a board's `cmd/relay`), and refuses requests from other web pages.
- The panel reads board layouts from the firmware configs itself. It showed no outputs or audio (changed since: see below).
- The room monitor is a web page, built view-only first and given commands later. The virtual speaker's "playing" indicator is on it.
- It always lists boards that have props in the local firmware configs (not the empty stubs), plus any other board it hears from.
- A saved "online" status shows as "waiting for heartbeat" until a live one arrives, then "stale" after 45 s.
- The monitor takes `--port`, `--web-port`, `--site`, `--room`, `--firmware` and `--name` (a client ID suffix). It has no broker host option.
- Monitor commands are sent at QoS 0, never retained, so none is stored and sent later. A command lost on the network is not retried.
- The monitor includes status refresh, with a warning that it drops the board's connection. It leaves out the cross drop, as spec 9.4's list does.
- Confirmation is asked for switched 5V off, status refresh, saving a dial combination, and arming on the `real` profile.
- Sequences and dial combinations are typed as JSON and checked before sending. Sequence steps with an explicit `pulses` list are not supported, nor are dial settings other than the combination.
- The monitor page hides ports with nothing configured, judged from `state`: a plain output port with no `prop` or signal names. Ports used by the bookshelf or dial appear as those props.
- Relay, switched 5V and status refresh sit in each board's header. The audio tile appears on boards that have props, since `state` does not say whether a board has a sound player.
- The monitor's page can switch between the `virtual` and `real` profiles while running. It chooses a profile only, never a broker address.
- The by-room view is parked.
- The drift check also lists firmware files and board configs whose contents changed ("check behaviour"), beyond spec 10's four checks.
- `exclusions.yaml` adds to the spec's list the firmware files the virtual room never runs or replaces: `boot.py`, `main.py`, `ethernet.py`, `vl53l0x.py`, `board_config.py` and `board_configs/template.py`.
- Uncovered imports are reported even after `--accept`. The check looks at names imported or used from the faked modules, not at new methods called on their objects.
- `./room` starts the boards, monitor and control panel. `start` needs the local Mosquitto for the boards and panel, and refuses to start a copy of something already running by hand.

Agreed for showing outputs (added to spec 9.1 and 9.3 in v0.8):

- The control panel shows outputs as well as inputs, and keeps a firing log. The monitor is unchanged.
- Two new sim topics per board: `view/outputs` (retained, current state) and `view/fired` (not retained, one message per change).
- `view/outputs` is `{"lock 12": {"name": "lock 12", "kind": "lock", "port": 6, "value": false}, ...}`. A `view/fired` message has the same fields plus `key` (its name in the view), `at` (seconds since 1970) and, when something turns off, `ms` (how long it was on). Audio changes carry `command`.
- Changes made while the launcher has no broker connection are dropped; the retained view is sent again on reconnecting.
- Only what the fake hardware was driven to do is reported, not the commands received. Pulse lengths are measured on the Mac.
- Output ports with nothing configured are reported once something drives them.
- A knocker LED's colour is given as red, green, blue, whatever the LED's wiring order.
- Not reported: sound playback, and the `test_pins` toggling of a knocker's LED data line.
- Panel indicators stay lit 2 s after a change. Deadbolts are shown as high or low.
- The firing log is lost when the panel restarts, and misses anything fired while the panel is not running. It is kept when a board stops or the broker is lost.
- In the log a pulse of up to 2 s is one line at its start time; anything held longer gets a second line when it turns off.
- A clock change that returns to a picture shown in the same run (gaps of 2 s or less) is folded into one "repeating pattern" line with a count, showing the latest picture. This also folds a quick on, off, on from Node-RED.

Added for MB-007's vampire LEDs (2026-12-08):

- A NeoPixel port whose config has `segments` is reported as a new output kind, `strip`, not `clock`. `value` maps each lit pixel (numbered from 1 in strip order) to its colour, with a `count` field giving the strip's length. This is beyond spec 9.3's list of kinds.
- The control panel draws a strip as two sides: pixels 1 to 16 down the left, 17 to 32 up the right.
- In the firing log, strip changes less than 0.25 s apart are folded into one "animation" line. "All off" always has its own line. Two commands sent within 0.25 s would also fold together.
- The monitor's `leds` command sends only the thirds, cycle, rainbow, pulse and all off. Single pixels and the pulse rate are not offered. The monitor shows the mode and lit thirds, not pixel colours, which the board does not report.

