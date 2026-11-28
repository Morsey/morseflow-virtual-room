# Status

Last updated: 2026-11-28.

## Done

Merged into `main` (`4857799`, [pull request 1](https://github.com/Morsey/morseflow-virtual-room/pull/1)):

- Design spec, `docs/virtual-room-device-spec.md` (draft v0.7), project instructions and `.gitignore`.
- Hardware shims (spec 2): `machine` (`Pin`, `Timer`, `I2C`, `UART`, `idle`), the MicroPython tick functions, `neopixel`, `ethernet` and `vl53l0x`.
- This status file and the rule in `CLAUDE.md` to keep it updated.

## In progress

Current branch: `all-boards`. The launcher now runs every board, or the ones named:

```
python -m virtualroom.launcher
python -m virtualroom.launcher mb_001 mb_006
```

It always uses the broker on `localhost` (options: `--port`, `--firmware`). Each board runs the unmodified `app.main()` in its own process, with its files in `run/<board_id>/` and its log lines labelled with the board ID. Ctrl-C stops them all.

`all-boards` is pushed to GitHub and not yet merged. Besides the above, it contains two earlier branches that are also not merged:

| Branch | Commit | Covers |
|---|---|---|
| `socket-shim` | `e9e57a0` | MicroPython-style sockets with a loopback-only guard |
| `launcher-one-board` | `921d033` | the launcher for one board and the broker safety guard (spec 2.1) |

All 151 tests passed on `all-boards`, including an end-to-end test of all ten boards against a temporary local broker.

All ten boards were also run by hand against the Mosquitto on this Mac. Each published `status` and `state` and obeyed `cmd/relay`, using about 45% of one processor core in total. Their retained messages were cleared afterwards.

Inputs have not been changed while a board is running, and nothing has been tested against real hardware.

Not yet built:

- restarting boards (spec 9.3)
- input defaults: until then candle sensors read active (spec 6.5)
- bookshelf wiring model (spec 7.3); until then the books read `between`, not `in`
- sim control channel (spec 9.3), control panel and room monitor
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
