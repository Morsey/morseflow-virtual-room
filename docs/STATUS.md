# Status

Last updated: 2026-11-28.

## Done

Merged into `main` (`58c7b33`, pull requests [1](https://github.com/Morsey/morseflow-virtual-room/pull/1) to [5](https://github.com/Morsey/morseflow-virtual-room/pull/5)):

- Design spec, `docs/virtual-room-device-spec.md` (draft v0.7), project instructions and `.gitignore`.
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
- This status file and the rule in `CLAUDE.md` to keep it updated.

## In progress

Current branch: `launcher-control`, not pushed or merged. It adds launcher control (spec 9.3), in two commits:

- start, stop and restart boards, and a retained status (`df528e7`)
- reload board configs and clear a board's saved state

```
mosquitto_pub -h localhost -q 1 -t morseflow-sim/prodigy/cmcm/_launcher/cmd -m '{"restart": "mb-005"}'
```

Commands: `start`, `stop`, `restart` and `clear_state` take a board ID; `reload_configs` takes `true`. The launcher now keeps running until Ctrl-C.

All 399 tests passed on `launcher-control`, including end-to-end control of boards over a temporary local broker. It was also tried by hand against the Mosquitto on this Mac, including force-killing the launcher (the broker cleared its status), and retained messages were cleared afterwards.

Nothing has been tested against real hardware.

Not yet built:

- fault injection (spec 9.2 and 9.3)
- control panel and room monitor
- `exclusions.yaml` and the drift check (spec 10)

## Open questions

- MicroPython behaviour assumptions, quoted from the commit message of `c99d96a`:
  > The 2**30 tick period and init() clearing an omitted pull are assumed
  > MicroPython behaviour, not verified against the firmware source.
- What does a real ToF sensor report with nothing in range? The virtual one uses 65535, as the spec says. A real board may not (unverified).
- **`cmd/status` drops the MQTT connection (firmware, not listed in spec 4.4).** The command is handled while the socket is non-blocking, so the immediate status publish finds no acknowledgement and raises `expected puback`. The board disconnects cleanly (no Last Will) and reconnects. Seen with QoS 0 and 1 against a local broker; the reconnect took about 3 to 5 seconds. Not observed on real hardware. It affects the monitor's planned refresh command (spec 9.4). Parked like the other firmware problems: the virtual room reproduces it. Should it be added to spec 4.4?
- Further `socket` assumptions, unverified on real hardware: a non-blocking read returns whatever part of the data has arrived.
- How should the network fault (spec 9.3) behave? Closing the connection tells the broker at once, unlike a pulled cable.
- Is timer lateness acceptable for the latch locks in practice? In the throwaway script, MB-003 pulses measured 25.2 to 26.4 ms against its 25 ms cap.
- If the launcher itself is force-killed (`kill -9`), the board processes keep running and must be stopped separately, although the status is cleared.
- If boards were ever split across sites or rooms, only the first room's status would be cleared after a force-kill (MQTT allows one Last Will).
- Should `clear_state` and the status format be added to spec 9.3?
- Nothing stops a second launcher starting the same boards; they would keep disconnecting each other.
- A sim command published as retained while the launcher is running is applied, because the broker does not mark it as retained then. It is rejected the next time a launcher starts.
- If the launcher is force-killed, the retained `view/inputs` messages stay on the broker.
- Dial turns slower than about 30 degrees per second may not register: each change is below the firmware's 1.5 degree deadband (20 failed and 40 worked in a probe).
- Should the dial `direction` field be added to spec 9.3?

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
- The socket shim will handle the network fault, designed and built with fault injection.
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
