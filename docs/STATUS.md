# Status

Last updated: 2026-11-28.

## Done

Merged into `main` (`e5ce798`, pull requests [1](https://github.com/Morsey/morseflow-virtual-room/pull/1) and [2](https://github.com/Morsey/morseflow-virtual-room/pull/2)):

- Design spec, `docs/virtual-room-device-spec.md` (draft v0.7), project instructions and `.gitignore`.
- Hardware shims (spec 2): `machine` (`Pin`, `Timer`, `I2C`, `UART`, `idle`), the MicroPython tick functions, `neopixel`, `ethernet`, `vl53l0x` and MicroPython-style sockets.
- Launcher for all boards, or the ones named, each running the unmodified `app.main()` in its own process, with the broker safety guard (spec 2.1):
  ```
  python -m virtualroom.launcher
  python -m virtualroom.launcher mb_001 mb_006
  ```
  It always uses the broker on `localhost` (options: `--port`, `--firmware`). Each board keeps its files in `run/<board_id>/`. Ctrl-C stops them all.
- This status file and the rule in `CLAUDE.md` to keep it updated.

## In progress

Current branch: `input-defaults`, pushed to GitHub and not yet merged. It adds:

- input defaults at launch (spec 9.3): RFID `no_card`, switches inactive, candle sensors idle
- the bookshelf wiring model (spec 7.3), with all books `in` at the start
- `inputs.py`, which can set RFID, switch, candle and book inputs by meaning inside a board process

All 242 tests passed on `input-defaults`. These include the real firmware hardware code on all ten board configs: at the defaults nothing is active, and each changed RFID, switch, candle and book input produced the matching event.

All ten boards were also run by hand against the Mosquitto on this Mac: candle sensors and switches were inactive, RFID readers showed `no_card`, and books showed `in`. Their retained messages were cleared afterwards.

Inputs cannot yet be changed while a board is running, and nothing has been tested against real hardware.

Not yet built:

- sim control channel (spec 9.3): changing inputs over MQTT, the animated dial and restarting boards
- fault injection (spec 9.2)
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
- If the launcher itself is force-killed (`kill -9`), the board processes keep running and must be stopped separately.
- Nothing stops a second launcher starting the same boards; they would keep disconnecting each other.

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
- A board that stops unexpectedly is reported but not restarted; the others keep running, and the launcher exits with an error code when it ends.
- Each board process calls `gc.freeze()` after loading, so the firmware's `gc.collect()` on every loop does not use about half a processor core per board.
- `inputs.py` can set every input state now, not only the defaults, for the sim channel to reuse.
- A switch is driven to its inactive level whatever its pull setting.
