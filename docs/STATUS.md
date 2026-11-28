# Status

Last updated: 2026-11-28.

## Done

Built and merged into `main` (`f454375`):

- Design spec, `docs/virtual-room-device-spec.md` (draft v0.7).
- Project instructions, `CLAUDE.md`.
- `.gitignore`.

No code is merged into `main` yet.

## In progress

Current branch: `launcher-one-board`. It adds a launcher that runs one virtual board:

```
python -m virtualroom.launcher mb_005
```

It always uses the broker on `localhost` (options: `--port`, `--firmware`), runs the unmodified `app.main()` in its own process, and keeps the board's files in `run/<board_id>/`. Ctrl-C stops the board.

It is based on `socket-shim` (`e9e57a0`, not pushed), which adds MicroPython-style sockets and a loopback-only guard. That is based on `docs-status`, which is in [pull request 1](https://github.com/Morsey/morseflow-virtual-room/pull/1) (not yet merged):

| Branch | Commit | Covers |
|---|---|---|
| `shims-pin-time` | `c99d96a` | `machine.Pin`; the MicroPython tick functions (`time_shim.py`) |
| `shims-timer-i2c` | `399a14e` | `machine.Timer` (one-shot), `machine.I2C` (dial angle, ToF scan), `vl53l0x` |
| `shims-uart-neopixel-ethernet` | `d6b3a9a` | `machine.UART` (DFPlayer audio), `machine.idle`, `neopixel`, `ethernet` |
| `docs-status` | `0943235` | this file and the "Status file" section in `CLAUDE.md` |

All 136 tests passed on `launcher-one-board`, including an end-to-end test of board `mb_005` against a temporary local broker.

Checks made with throwaway scripts, not kept in the repo:

- The real `MorseboardHardware` built on the shims for board configs `mb_001` to `mb_010` without errors (at `d6b3a9a`). This did not cover changing inputs.
- The real MQTT client and service, through `socket_shim`, connected to a temporary local broker, published `status` and `state`, and obeyed `cmd/relay`. This used a stand-in for the hardware.

With the launcher, run by hand:

- `mb_005` ran against the Mosquitto on this Mac, published `status` and `state`, and obeyed `cmd/relay`. Its retained messages were cleared afterwards.

Only `mb_005` has been run as a whole board. Nothing has been tested against real hardware.

Not yet built:

- running all the boards together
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
- If the launcher itself is force-killed (`kill -9`), the board process keeps running and must be stopped separately.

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
