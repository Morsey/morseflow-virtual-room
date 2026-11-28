# Status

Last updated: 2026-11-28.

## Done

Built and merged into `main` (`f454375`):

- Design spec, `docs/virtual-room-device-spec.md` (draft v0.7).
- Project instructions, `CLAUDE.md`.
- `.gitignore`.

No code is merged into `main` yet.

## In progress

Current branch: `docs-status`. It adds this file and the "Status file" section in `CLAUDE.md`.

It is based on `shims-uart-neopixel-ethernet`, so it also contains three shim batches that are not merged into `main`:

| Branch | Commit | Covers |
|---|---|---|
| `shims-pin-time` | `c99d96a` | `machine.Pin`; the MicroPython tick functions (`time_shim.py`) |
| `shims-timer-i2c` | `399a14e` | `machine.Timer` (one-shot), `machine.I2C` (dial angle, ToF scan), `vl53l0x` |
| `shims-uart-neopixel-ethernet` | `d6b3a9a` | `machine.UART` (DFPlayer audio), `machine.idle`, `neopixel`, `ethernet` |

All 98 unit tests passed at `d6b3a9a`.

A throwaway script, not kept in the repo, built the real `MorseboardHardware` on these shims for board configs `mb_001` to `mb_010` without errors. It did not cover MQTT, `app.py` or changing inputs. Nothing has been tested against real hardware.

Not yet built:

- `socket` wrapper
- launcher, including the broker safety guard (spec 2.1)
- bookshelf wiring model (spec 7.3); until then the books read `between`, not `in`
- sim control channel (spec 9.3), control panel and room monitor
- `exclusions.yaml` and the drift check (spec 10)

## Open questions

- MicroPython behaviour assumptions, quoted from the commit message of `c99d96a`:
  > The 2**30 tick period and init() clearing an omitted pull are assumed
  > MicroPython behaviour, not verified against the firmware source.
- What does a real ToF sensor report with nothing in range? The virtual one uses 65535, as the spec says. A real board may not (unverified).
- Which part of the virtual room handles the network fault (spec 9.3)? To be decided with the `socket` wrapper.
- Is timer lateness acceptable for the latch locks in practice? In the throwaway script, MB-003 pulses measured 25.2 to 26.4 ms against its 25 ms cap.
- The firmware folder has its own `board_config.py` (for `mb-004`). The launcher must make sure each board's injected config takes priority.

## Decisions since the spec

Agreed while building the shims:

- ToF out of range stays 65535, as in the spec, until checked on a real board.
- Late timer pulses are accepted and reported as measured.
- Each fake ToF sensor is identified by its SDA pin. The fake dial answers on any I2C bus.
- `machine.idle()` sleeps 1 ms.
- Every virtual board reports the IP address `127.0.0.1`.
- Malformed audio frames are recorded but not decoded, with no error.
- NeoPixel colours are stored as the firmware writes them, so GRB strips stay reordered.
