# Virtual Room: Device-Layer Spec (Morseboard firmware)

**Status:** draft v0.8. What has been built is recorded in `docs/STATUS.md`.
**Changes from v0.7:** the control panel also shows outputs and keeps a firing log (9.1); new `view/outputs` and `view/fired` sim topics (9.3).
**Changes from v0.6:** sim topic layout approved; book resting state confirmed as `in`; firmware issues in 4.4 parked (to be fixed later, not part of this build).
**Changes from v0.5:** all remaining firmware read (MQTT client, doorknob, bookshelf, ToF, RFID, candle, latch lock, ethernet, stub configs, boards/test-plan/status-log docs). Two MQTT robustness problems in the firmware are now **confirmed by test** (4.4). The virtual room needs a socket shim (2). Dial input must be animated (7.2). Power-loss simulation corrected (9.2). Candle idle level, ToF out-of-range and MB-006 port 5 added.
**Changes from v0.4:** first draft of the sim control topic design (9.3) for review; expectation recorded that the monitor will eventually replace a Node-RED engineering dashboard (decision deferred).
**Changes from v0.3:** monitor written in Python; armed timeout set to 5 minutes; event log set to the last 1,000 events in memory.
**Changes from v0.2:** stub boards included in the virtual room; virtual speaker shows a playing indicator.
**Changes from v0.1:** three-piece structure (virtual room, room monitor, Node-RED); the room monitor is now specified; broker profiles and a launcher safety guard added; decisions recorded in section 13.
**Derived from:** MorseFlow, commit `12f82446561d42999aa6574625571d454f57af91` (zip downloaded 2026-11-27).
**Scope of first build:** the shared Morseboard firmware in `firmware/morseboard/` and board configs `mb_001` to `mb_010`. Standalone firmware in `firmware/pib/` is excluded (see section 10).

Legend used throughout:
- **[code]** read directly from the firmware source
- **[docs]** taken from the repo's markdown docs, not confirmed in code
- **[proposed]** new design for the virtual room, not part of the firmware
- **[not yet read]** exists in the firmware but I have not read it yet

---

## 1. Purpose and structure

A virtual room that is indistinguishable from the real one as seen from MQTT, plus a separate monitor that can watch either room. Node-RED (or any other client) must not be able to tell whether it is talking to real Morseboards or the virtual room.

Three pieces:

1. **Virtual room** (new): a Python launcher running the real Morseboard firmware against fake hardware, one process per board, on a local broker. It is the **only** place inputs (RFID, switches, dial, books, distance) can be simulated, through its own control panel and sim channel (section 9).
2. **Room monitor** (new): a separate, read-only process. It shows the status of every board and prop and can send output commands (LED colours, open locks, knocks, audio), as Node-RED does. It **cannot simulate inputs**. Pointed at the virtual broker it shows the virtual room; pointed at the real broker it shows the real room (section 9.4).
3. **Node-RED** (existing plan): all puzzle and game logic. Unaware of which room it is connected to.

No puzzle or game logic belongs in the virtual room or the monitor.

## 2. Approach: run the real firmware

[proposed] The firmware's MicroPython dependencies are narrow, so the virtual room runs the unmodified `firmware/morseboard/` files under normal Python on macOS, with fake versions of the hardware modules.

Why this matters: the boards contain real local logic (the knock-sequence engine, doorknob combination checking, bookshelf scanning and debounce, RFID aggregation, candle triggering, latch-lock safety clamps). Reusing the firmware means refreshing the repo updates all of it automatically.

**What the firmware imports that needs a fake** [code]:

| Module | Used for | Fake behaviour |
|---|---|---|
| `machine.Pin` | all prop I/O (61 uses). **Polled, no interrupts.** The onboard LED code also tries string ids such as `"LED"` | settable input level; remembers output level; supports `init(mode, pull)` (the bookshelf scan re-modes pins); an undriven input reads 1 with `PULL_UP`, otherwise 0 |
| `machine.Timer` | one-shot latch-lock pulses (`Timer(-1).init(period, mode=ONE_SHOT, callback, hard=True)`; `deinit()`) | one-shot timer that fires the callback from a helper thread |
| `machine.I2C` | doorknob: AS5600 at 0x36, `readfrom_mem(0x36, 0x0C, 2)` returns the angle as a 12-bit big-endian value. ToF: `scan()` must list 0x29 | returns the simulated angle; reports the ToF address while that sensor is "present" |
| `vl53l0x` module | ToF: `VL53L0X(i2c, address=, io_timeout_ms=)` then reads `.range` (mm; 65535 means out of range; raising means a read error) | **shadow module** placed ahead of the firmware directory, so the real 25 KB driver is never used |
| `machine.UART` | DFPlayer audio (10-byte frames to UART0) | records frames; decodes track, volume, stop |
| `machine.SPI`, `network`, and the `ethernet` module | W5500 Ethernet | shadow the `ethernet` module with an `EthernetService` that is always ready and reports a fake IP (`update`, `is_ready`, `ip_address`) |
| **`socket`** (used by `mqtt_client.py`) | the bundled client calls `sock.read(n)`, `sock.write(b)` and `sock.setblocking()`. These exist on MicroPython sockets but **not on CPython sockets** (confirmed by test). In non-blocking mode `read` returns `None` when no data is waiting | a thin wrapper around a normal socket that provides MicroPython-style `read` (returns `None` instead of raising) and `write` |
| `neopixel.NeoPixel` | knocker LEDs, clock face | records pixel colours on `write()` |
| `machine.idle`, `time.ticks_ms/ticks_us/ticks_add/ticks_diff` | main loop and timing | short sleep; tick functions added to the `time` module (this worked in the probe tests) |

`app.main()` then runs **unmodified** in each board process. Only the shim modules and the injected `board_config` are new code.

**One process per virtual board.** `config.py` stores the board identity in module-level globals (`BOARD_ID`, `TOPIC_ROOT`), so each board needs its own Python process. A launcher starts one per `board_configs/mb_xxx.py`, sets `MQTT_HOST` to the local broker, and gives each its own working directory (the doorknob writes `doorknob_config.json`). No firmware edits are required: the launcher supplies the `board_config` module.

### 2.1 Broker safety guard [proposed]

The firmware's default broker is `cmcm.local` (`config.MQTT_HOST`) and virtual boards use the **same board IDs as the real boards** (`mb-001` and so on). A virtual board that connected to the real broker would take over the real board's client ID, knocking it offline, and would publish fake status and state into the real room's topics. The launcher must therefore:

1. Always set `MQTT_HOST` to `localhost` for every virtual board (through the injected `board_config`), and clear `MQTT_USERNAME` and `MQTT_PASSWORD`.
2. Resolve the broker address before starting any board and **refuse to start** unless it is a loopback address. This is a hard check, not trust in the override.
3. Never pass the real broker's address to the launcher at all. The virtual broker is `localhost` on the development Mac and is never run on the cmcm machine.

A Homebrew Mosquitto listens on localhost only unless configured otherwise, which suits a virtual broker that should never be reachable from the room network.

### 2.2 Process control and fault realism [proposed]

Killing a board process closes its TCP connection, and the broker then notices straight away and publishes the Last Will. That is **not** what a power loss on a wired board looks like: there the TCP connection just goes quiet, and the broker only notices when the keepalive runs out (about 45 s here). So two different faults are needed:

| Fault | How | What the broker does |
|---|---|---|
| Crash / reboot | `SIGKILL`, then optionally restart | Last Will published immediately |
| Power pulled or cable unplugged | `SIGSTOP` (process frozen, connection left open), `SIGCONT` to resume | Last Will published after about 1.5 times the keepalive, roughly 45 s |

The firmware's own reboot behaviour (safe defaults, republish status and state) comes from restarting the process.



## 3. MQTT conventions [code]

| Item | Value |
|---|---|
| Topic root | `morseflow/<SITE>/<ROOM>/<BOARD_ID>`, defaults `SITE=prodigy`, `ROOM=cmcm` |
| Client ID | the board ID (for example `mb-001`) |
| QoS | 1 for everything (`MQTT_QOS`) |
| Clean session | true |
| Keepalive | 30 s |
| Subscription | `<root>/cmd/#` |
| Payloads | JSON objects. An empty payload is treated as `{}` |
| Default broker | `cmcm.local:1883`, overridden per board in practice |

**Reconnect:** on connection loss the board retries every `RECONNECT_INTERVAL_MS` (5000 ms), indefinitely. On reconnect it republishes `status` and `state`.

## 4. Board-level messages

### 4.1 `status` (retained) [code]

Online:
```json
{"status": "online", "board_id": "mb-001", "firmware": "morseboard-skeleton", "ip": "192.168.10.51", "uptime_ms": 123456}
```
Last Will, delivered by the broker (retained):
```json
{"status": "offline", "board_id": "mb-001"}
```
- Published on connect, then every `STATUS_INTERVAL_MS` (30000 ms). This is the heartbeat.
- `ip` is only present when known.
- **No pings are ever sent.** `MQTTClient.ping()` exists but nothing calls it, so the connection is kept alive only by the board's own publishes (status and state every 30 s, plus events). The broker disconnects a client after about 1.5 times the keepalive (45 s) of silence, so raising `STATUS_INTERVAL_MS` above about 45 s would make boards drop and reconnect repeatedly. [code]
- **Detection delay:** with a 30 s keepalive, an ungraceful loss (power pulled) is normally only detected by the broker after about 1.5 times the keepalive, so roughly 45 s. The engineering dashboard's offline threshold should allow for this. (General MQTT behaviour; broker settings can change it.)

### 4.2 `state` (retained) [code]

Published on connect, every 30 s, whenever hardware state changes, and on `cmd/status`.

```json
{
  "board_id": "mb-001",
  "state": {
    "prop_5v_enabled": true,
    "relay_enabled": false,
    "ports": { "1": {...}, "2": {...}, "...": {...}, "8": {...} },
    "demon_seals": {"readers": [...], "all_correct": false},
    "candles": [...],
    "switches": [...],
    "tof_sensors": [...],
    "doorknob": null,
    "sequence": {"active": false, "step_index": 0, "pulse_index": 0, "phase": null},
    "bookshelf": {...},
    "latch_locks": [...]
  }
}
```
- `bookshelf` appears only on boards with a bookshelf matrix; `latch_locks` only if any lock ports exist.
- `prop_5v_enabled` is `null` when switched-5V control is disabled (MB-006).
- Quirk: the key is named `demon_seals` on every board, even those with no demon-seal readers (it then holds an empty reader list and `all_correct: false`).

### 4.3 `event` (not retained) [code]

```json
{"board_id": "mb-001", "event": "<type>", "data": {...}}
```
Event types: `rfid`, `switch`, `candle`, `tof`, `latch_lock`, `bookshelf`, `doorknob`, `audio`.

### 4.4 Board commands [code]

| Topic suffix | Payload | Effect |
|---|---|---|
| `cmd/power` | `{"enabled": bool}` | switched 5V on or off (ignored when control disabled) |
| `cmd/relay` | `{"enabled": bool}` | optional onboard relay |
| `cmd/status` | `{}` | republish `status` and `state` |
| `cmd/audio` | see 7.4 | DFPlayer commands |
| `cmd/port/<n>` | depends on port type | see section 6 |
| `cmd/latch_lock/<label>` | `{"open": true, "duration_ms": n}` | see 6.4 |
| `cmd/demon_knocker/<n>` | see 6.7 | knock |
| `cmd/demon_led/<n>` | see 6.7 | LED only |
| `cmd/sequence` | see 7.1 | knock and LED sequence |
| `cmd/doorknob/config` | see 7.2 | set combination |
| `cmd/doorknob/reset` | `{}` | reset progress |

Unknown suffixes are ignored silently.

**Confirmed robustness problems [code, reproduced with the real `mqtt_client.py` and `mqtt_service.py` against a fake socket; not yet observed on hardware]:**

1. **A burst of commands can drop the connection.** The client's `publish` (QoS 1) waits for the next packet from the broker and requires it to be the PUBACK. If a command's PUBLISH is already queued ahead of the PUBACK, the command runs (its callback executes) but `publish` then raises `expected puback`. The board treats that as a failed publish, sends a clean DISCONNECT (so **no Last Will fires**) and reconnects. Commands sent during the gap are lost. The trigger is realistic: for example Node-RED sends several commands back to back, the board handles the first, publishes `state` or an `event`, and the second command is next in the socket. The reconnect retry interval is `RECONNECT_INTERVAL_MS` (5000 ms), and the first attempt may be sooner.
2. **A bad command drops the connection.** Malformed JSON, a non-numeric port or lock number in the topic (`cmd/port/abc`), or a port above 8 (`cmd/port/9`) raises inside the message callback. The board marks the connection lost (without a clean disconnect), reconnects, and the command is dropped. Reproduced for malformed JSON, `abc` and `9`.
3. **`cmd/port/0` acts on port 8.** The port index is `ports[n - 1]`, so 0 becomes index -1, the last port. Harmless in practice but wrong.

Because the virtual room runs the same code, it reproduces all three, which makes it a good place to test them (send a rapid burst of commands to one virtual board and watch its `status` topic and the launcher log). **Parked:** these are to be fixed later and are not part of this build. Whether to fix the firmware is your decision: the likely fix for (1) is to keep reading packets in `publish` until the PUBACK arrives (handling any PUBLISH that comes first), and for (2) and (3) to validate the topic and payload before acting. Neither fix is applied or assumed anywhere in this spec.

## 5. Ports and pins [code]

Eight RJ45 prop ports per board. Each carries Signal A and Signal B (plus GND, switched 5V, 12V).

| Port | Signal A (GPIO) | Signal B (GPIO) |
|---|---|---|
| 1 | 2 | 3 |
| 2 | 4 | 5 |
| 3 | 6 | 7 |
| 4 | 8 | 9 |
| 5 | 10 | 11 |
| 6 | 12 | 26 |
| 7 | 13 | 27 |
| 8 | 14 | 28 |

Reserved (not usable by props): GPIO0/1 DFPlayer UART, GPIO15 switched 5V enable, GPIO16 to 21 W5500 Ethernet, GPIO22 relay.

A port's type is chosen by which config dictionary lists it, in this precedence: `TOF_PORTS`, `CANDLE_PORTS`, `DEMON_KNOCKER_PORTS`, `NEOPIXEL_CHASE_PORTS`, `LATCH_LOCK_PORTS`, `CROSS_DROP_PORTS`, `RFID_INPUT_PORTS`, `SWITCH_INPUT_PORTS`, `DUAL_SWITCH_INPUT_PORTS`, otherwise a generic output port. A port whose pins are claimed by the bookshelf or doorknob becomes `reserved`.

Per-port state appears under `state.ports["<n>"]` with a `mode` field naming the type.

**MB-006 reserved ports [code]:** the bookshelf claims GPIO0 to 8, so ports 1 to 4 are reserved (owner `bookshelf`), and the doorknob claims GPIO10 and 11, so **port 5 is also reserved** (owner `door_knob`). `docs/cmcm/boards.md` only mentions ports 1 to 4.

## 6. Port types

### 6.1 Generic output (`mode: "output"`) [code]
Both signals are outputs. Default for any unconfigured port.
- Command `cmd/port/<n>`: `{"a": true | false | {"pulse_ms": n}, "b": ...}`. Named signals from config (`signal_a`, `signal_b`, for example `door_AB`) are accepted in place of `a` and `b`. `{"test_pins": true, "duration_ms": n}` pulses A then B.
- State: `a`, `b`, `a_pulse_active`, `b_pulse_active`, `pin_test_active`, `pin_test_step`, plus `prop` and named-signal values when configured.
- Safe default: both low, unless `initial_a` or `initial_b` is set.
- No events.

### 6.2 RFID input (`mode: "rfid_input"`) [code, docs]
Reads two lines from a PIB. Config says which line means correct and which means wrong (all current boards: A = wrong, B = correct).
- Reader states: `no_card`, `correct`, `wrong`, `invalid` (both lines high). [docs for the exact mapping]
- **No debounce:** a change is reported as soon as it is read. Both lines are plain inputs with no pull resistors, and a reader is decoded as: correct only, `correct`; wrong only, `wrong`; both, `invalid`; neither, `no_card`. An undriven pair therefore reads `no_card`. [code, confirmed]
- Event `rfid` on any change:
```json
{"port": 3, "rfid": "correct", "previous": "no_card", "prop": "demon_seal_1", "reader": 1,
 "readers": [{"port": 3, "rfid": "correct", "prop": "demon_seal_1", "reader": 1}, ...],
 "all_correct": false}
```
- State: `a`, `b`, `rfid`, `prop`, `reader`, `correct_signal`, `wrong_signal`.
- Commands ignored.

### 6.3 Switch input (`mode: "switch_input"`) [code]
One input pin with configurable pull (up, down, none), `active_value` and `debounce_ms` (default `SWITCH_DEBOUNCE_MS` = 50).
- Event `switch`: `{port, active, prop, sensor, previous, switches: [...]}`.
- State: switch status plus `raw`, `signal`, `active_value`.
- Commands ignored.

### 6.4 Latch lock (`mode: "latch_locks"`) [code]
Up to two locks per port (Signal A and Signal B), each addressed by a **lock label** in config (`signal_a_lock`, `signal_b_lock`).
- Command: `cmd/latch_lock/<label>` with `{"open": true}` and optional `duration_ms`. `open` must be true, otherwise ignored. The board searches all lock ports for the label; an unknown label is ignored.
- The pulse is clamped to `LATCH_LOCK_MAX_PULSE_MS`; a duration of 0 is ignored; a request while that lock's pulse is still active is ignored. The pulse timer is armed for at most max minus 1 ms.
- Pulse limits [code, from board configs]: global default pulse and max are both 100 ms; MB-003 overrides to 24 and 25 ms; MB-007 and MB-010 use the 100 ms default.
- Event `latch_lock` when the pulse ends: `lock`, `port`, `signal`, `actual_pulse_us`, `actual_pulse_ms`. [docs]
- State: `locks: [{lock, port, signal, open_pulse_active}]`, `pulse_ms`, `max_pulse_ms`.
- The lock is a short pulse, not a held state. Whether the physical latch stays open is a property of the hardware, so the virtual lock should show "pulsed open" and then a recently-opened indicator.

### 6.5 Candle (`mode: "candle"`) [code, docs]
Signal A drives the candle LED; Signal B reads an active-low IR "lit detected" sensor.
- Command `cmd/port/<n>`: `{"on": true, "duration_ms": n}` or `{"off": true}`.
- Auto-trigger from the sensor is controlled by config; MB-001 and MB-007 disable it, so the candle only changes on commands.
- The IR sensor counts as **active when its pin reads 0** (`CANDLE_SENSOR_TRIGGER_VALUE`), and the pin has no pull. So the simulated pin must be **driven high when idle**; left undriven it would read 0 and every candle would look active from the start. [code]
- Event `candle` on sensor change: `{port, candle_on, sensor_active, prop, candle, armed_for_trigger, candles: [...]}`.
- State: `a`, `b`, `candle_on`, `sensor_active`, `armed_for_trigger`, `prop`, `candle`.

### 6.6 Cross drop (`mode: "cross_drop"`) [code]
Signal A is a solenoid; Signal B is an active-low reed switch with pull-up.
- Command: `{"drop": true, "duration_ms": n}` (default 500 ms, capped at 1000 ms; `{"pulse": true}` also works).
- Reed changes publish the standard `switch` event; the reed appears in `state.switches` as prop `cross_drop`.
- State: `solenoid_pulse_active`, `reed`, `pulse_ms`, `max_pulse_ms`.

### 6.7 Demon knocker (`mode: "demon_knocker"`) [code, docs]
Signal A is a solenoid; Signal B is a NeoPixel data line (1 pixel; MB-002 knockers 4 and 5 use GRB colour order, but commands always use normal RGB).
- `cmd/demon_knocker/<n>` (n = knocker number): `{"knock": true}` or `{"knocks": 3, "knock_ms": 120, "pause_ms": 180, "pixel": [r,g,b], "pixel_pulse": true}`; `{"off": true}` stops; `{"stop": true}` stops the running sequence. Providing a `pixel` implies `pixel_pulse`.
- `cmd/demon_led/<n>`: `{"pixel": [r,g,b]}` or `{"off": true}`; never moves the solenoid.
- `cmd/port/<n>` also works: `knock`, `knock_ms`, `solenoid`, `solenoid_ms`, `pixel`, `off`, `test_pins`.
- State: `solenoid_on`, `solenoid_pulse_active`, `pixel`, `pixel_color_order`, `prop`, `knocker`, pin-test fields.
- No events.

### 6.8 Clock face / NeoPixel chase (`mode`: `test_flash`, `numbers`, etc.) [code]
24 NeoPixels on one signal (MB-004 port 8 Signal B): inner 1 to 12 and outer 13 to 24 map to clock positions 1 to 12.
- Commands: `{"test_flash": "start"|"stop"}` (0.25 Hz chase), `{"test_image": "rgb"}`, `{"test_off": true}` or `{"all_off": true}`, `{"flash_numbers": [..], "duration_ms": n, "color": [r,g,b]}`, `{"numbers_on": [..], "color": ...}`, `{"numbers_off": [..]}`.
- State: `pixel_count`, `step_count`, `current_pixel`, `numbers_on`, `flashing_numbers`, `color`, `step_interval_ms`, `prop`.
- LEDs are off at boot. No events.

### 6.9 ToF sensor (`mode: "tof"`) [code]
Direct VL53L0X over I2C; port signals A and B are SDA and SCL. Sensor address 0x29 by default.
- **Timing:** first read 500 ms after boot (`power_settle_ms`), then every 250 ms; after an error, a reconnect attempt every 5000 ms.
- **Status values:** `initializing`, `ready`, `out_of_range` (a reading of 65535 or more; `distance_mm` and `near` become `null`), `error`.
- **`near` logic:** the first reading sets `near` by the threshold (default 300 mm). While near, it stays near until the distance exceeds threshold plus hysteresis (20 mm); while far, it becomes near at or below the threshold.
- **When an event is published:** status changes, `near` changes, or the distance differs by more than `report_delta_mm` (default 50) from the last reported value. The first valid reading always counts, so **each sensor publishes a `tof` event shortly after startup**.
- Event `tof`: `{mode, port, sensor, prop, status, distance_mm, near, near_threshold_mm, hysteresis_mm, report_delta_mm, i2c_id, address, [error], previous_status, previous_near, sensors: [...]}`. The docs' example omits several of these fields.
- State (`state.tof_sensors` and the port state) has the same fields without the `previous_*` and `sensors` keys.
- Commands are ignored.

### 6.10 Reserved [code]
`{"mode": "reserved", "owner": "bookshelf" | "door_knob" | "bookshelf+door_knob"}`. Commands ignored.

## 7. Board-level features

### 7.1 Knock/LED sequence engine [code]
`cmd/sequence` with `{"steps": [...]}` (or `{"sequence": [...]}`) or `{"stop": true}`. Runs without blocking. Steps are `{"action": "led", "led": n, "pixel": [r,g,b], "after_ms": n}` or `{"action": "knocker", "knocker": n, ...}` with `knocks`, `knock_ms`, `pause_ms`, `pixel`, `pixel_pulse`, `after_ms`, or an explicit `pulses` list. Defaults: knock 120 ms, pause 150 ms, after 0, pixel white. A new sequence replaces the running one. Reported in `state.sequence`. This engine is long; the virtual room gets it for free by running the real code.

### 7.2 Doorknob (MB-006) [code]
AS5600 dial on I2C1 (GPIO10 and 11, address 0x36), polled every 50 ms. The combination is checked on the board. No outputs are driven; success is reported over MQTT only.

- **Reading:** angle = raw (12 bits) x 360 / 4096. A read failure publishes one `error` event (with the error text), and `recovered` when reads work again.
- **Progress logic:** each poll takes the shortest signed angle change since the previous poll (range -180 to +180), applies `clockwise_sign`, and ignores changes below the 1.5 degree deadband. A step is accepted when the dial is within tolerance (10 degrees) of the target, has overrun by no more than 15 degrees in the required direction, and has accumulated at least `min_travel` degrees of travel in that direction. Arriving at a target from the **wrong direction** resets progress; wrong-way movement elsewhere is tolerated.
- **Events** (`doorknob`), each carrying the full state plus a `reason`: `angle` (each time a 10-degree key point is crossed, with `key_angle_degrees`; repeated samples at the same key point are suppressed), `step`, `success`, `wrong_direction`, `reset`, `auto_reset`, `configured`, `error`, `recovered`. No event for the first sample after boot. The `startup_reset` at boot is **not** published.
- **State** (`state.doorknob`): `prop`, `ready`, `raw_angle`, `angle_degrees`, `step_index`, `step_count`, `next_step`, `last_direction`, `distance_to_target_degrees`, `solved`, `error`. It is `null` on boards without a doorknob.
- **Auto reset:** 2000 ms after `success` (`auto_reset_ms`).
- `cmd/doorknob/config`: `{"sequence": [{"target": 0, "direction": "cw"|"ccw"|"either", "min_travel": n}], "tolerance_degrees", "target_overturn_degrees", "direction_deadband_degrees", "clockwise_sign": 1|-1, "auto_reset_ms", "save": bool}`. The change resets progress and publishes a `configured` event containing the new configuration; invalid settings publish a `config_error` event and keep the old ones. With `save: true` the board writes `doorknob_config.json` to its working directory and loads it at boot, **overriding the board config**. `cmd/doorknob/reset`: `{}`.
- **For the virtual room:** because progress depends on small per-poll changes, **a dial set by clicking must be animated**, not teleported. A jump of 180 degrees or more between polls is ambiguous or reversed, and distance and direction would not accumulate sensibly. The launcher should move the simulated angle towards the requested angle at a configurable rate (default proposed: 120 degrees per second), which also lets the panel show a physical dial turning. The saved `doorknob_config.json` lives in each board's working directory and persists between runs, so the launcher needs a "clear saved state" action.

### 7.3 Bookshelf (MB-006) [code]
10 books, each with an "in" and an "out" reed switch, scanned as a 5-column by 4-row matrix.

| Row index | GPIO | Meaning |
|---|---|---|
| 0 | 5 | shelf 1 (books 1 to 5), out |
| 1 | 6 | shelf 1, in |
| 2 | 7 | shelf 2 (books 6 to 10), out |
| 3 | 8 | shelf 2, in |

Columns are GPIO0 to 4. Book n (1 to 5) is in column 5-n, and book n (6 to 10) is in column 10-n.

- **Scan sequence per column:** all matrix pins driven low for a 10 ms discharge; rows switched to inputs with pull-down; the column driven high; 10 ms settle; rows read. One full pass takes about 100 ms.
- **Model needed by the fake pins:** a row input reads 1 if it is currently an input and the driven-high column has that book's switch closed in that row; otherwise 0.
- **Debounce:** a switch must read the same new value for 3 consecutive full scans, so a change appears about 300 ms after it happens.
- **States:** `in` (in closed, out open), `out`, `between` (neither closed), `both`. States are `unknown` until the first full scan completes, which sets them **without publishing events**.
- Event `bookshelf`: `{prop, book, state, previous, in_closed, out_closed, books: [ten entries]}`. State (`state.bookshelf`): `{prop, ready, books: [{book, state, in_closed, out_closed} x 10]}`. The docs' example shows `books: []`; the code sends all ten.

### 7.4 Audio (DFPlayer) [code]
`cmd/audio`: `{"volume": 0..30}`, `{"play_track": n}`, `{"stop": true}`; any combination. Each valid command produces an `audio` event:
```json
{"status": "command_sent", "commands": {"volume": 20}, "feedback": "UART command sent; playback state is not confirmed"}
```
Playback state is never reported back. The virtual room does not play sound; its speaker shows a "playing" indicator with the requested track and volume. Because the firmware never reports playback state, the indicator cannot know when a track ends: it stays until a `stop` command or the next `play_track`. Enabled by default; disabled on MB-006.

## 8. Board inventory (from board configs)

| Board | Props | Notes |
|---|---|---|
| mb-001 | candles on ports 1 to 2; RFID readers (demon seals 1 to 5) on ports 3 to 7 | candle auto-trigger off |
| mb-002 | demon knockers 1 to 3 (ports 1 to 3), 4 to 5 (ports 6 to 7); cross drop on port 8 | ports 4 and 5 are broken and unused |
| mb-003 | RFID readers (beasts 1 to 4) ports 1 to 4; latch locks 2 and 13 (port 5), 12 (port 6); pull cord and vampire-delay dual switch (port 7) | lock pulse 24 ms, cap 25 ms |
| mb-004 | latch lock 4 (port 6); door deadbolts output port 7 (`door_AB`, `door_BC`, held HIGH = locked); clock face 24 NeoPixels (port 8) | deadbolts release when LOW |
| mb-005, 008, 009 | stub config files (43 bytes each, contents not read) | boards that will exist later; included in the virtual room now as boards with only generic output ports, and updated as their configs fill in |
| mb-006 | bookshelf (10 books) and doorknob dial on special terminals | DFPlayer off, 5V control off |
| mb-007 | candles 1 to 3 (ports 1 to 3); BCDoor ToF (port 4); latch lock 1 (port 5); DFPlayer | |
| mb-010 | ToF 1 and 2 (ports 1 to 2); latch locks 1 and 2 (port 3); RFID readers (dolls 1 to 3) ports 5 to 7; reed switch (port 8) | port 4 generic outputs |

The launcher builds this list from the files at runtime; this table is a snapshot only.

## 9. Virtual room control panel and room monitor [proposed]

### 9.1 Virtual room control panel (virtual room only)

The only place inputs are simulated. It talks to the launcher over the sim channel (9.3), never to the real room.

| Element | Control | What it drives |
|---|---|---|
| RFID reader | select: no card, correct, wrong, invalid | the two status lines (per config) |
| Switch / reed / pull cord | toggle | the pin, honouring `active_value` and pull |
| Candle IR sensor | toggle | the lit-detected pin |
| ToF sensor | slider, mm, plus an "out of range" option (reads 65535) | the fake sensor's distance |
| Doorknob dial | rotary control, 0 to 359 degrees; **animated** towards the target at a set rate (7.2) | the fake AS5600 angle |
| Bookshelf | per-book state: in, out, between, both | the matrix wiring model |

**Outputs.** The panel also shows what each output is **driven to**, read from the fake hardware, not from the commands sent: knockers and their LEDs, latch locks, cross drop, candles, plain outputs such as the door deadbolts (shown as high or low), clock face, audio commands, relay and switched 5V. It is for checking that Node-RED fires props correctly. A command that does nothing shows nothing.

- Each board lists its outputs. One that has just changed is highlighted for 2 s, so a short pulse can be seen, with how long it was last on. An output port with nothing configured appears once something drives it.
- A **firing log** for the whole room, newest first, with a board filter and a clear button. The panel server keeps the last 500 entries, only while it is running.
- In the log a pulse of up to 2 s is one entry at its start time; anything held longer gets a second entry when it turns off. A clock picture repeated within one run (gaps of 2 s or less) is folded into one entry with a count.
- Not shown: sound playback, and the `test_pins` toggling of a knocker's LED data line. Pulse lengths are measured on the Mac and can run a few milliseconds longer than on a real board.

### 9.2 Fault injection (per virtual board)
- Crash or reboot (`SIGKILL`): the Last Will fires immediately.
- Power pulled or cable unplugged (`SIGSTOP`): the connection stays open and goes silent, so the Last Will fires only after about 45 s. This is the realistic case (2.2).
- Network or broker drop and reconnect.
- ToF sensor missing (status `error`, retried every 5 s).
- Doorknob sensor error.
- Stuck input (pin held regardless of the control).
- Malformed command (to exercise the reconnect behaviour in section 4.4).

### 9.3 Sim control channel (approved)

**Root.** `morseflow-sim/<site>/<room>/<board_id>/...`, mirroring the real board addressing (`<site>` and `<room>` default to `prodigy` and `cmcm`).

**Why a separate root and not a subtopic of `morseflow/`:** Node-RED and the monitor subscribe under `morseflow/...`, and the boards subscribe to `<board root>/cmd/#`. Keeping sim traffic outside that tree means it can never be mistaken for device traffic or picked up by a wildcard. The monitor never subscribes or publishes here. The channel only exists on the virtual broker (the launcher guard in 2.1 applies).

**Rules.**
- JSON object payloads, QoS 1, not retained (except `view/inputs` and `view/outputs`, below).
- Inputs are expressed in **meaning, not voltage** ("active", "correct", "distance_mm"); the launcher converts to pin levels using the board's real config (`active_value`, `correct_signal`, pull, polarity). This keeps the panel and tests independent of wiring.
- Inputs are addressed by **physical port number** (the same numbers the firmware uses). Prop names are labels only, shown by the panel from the board config.
- The launcher checks every command against the board config. A command for a port or element the board doesn't have is rejected and logged, never forwarded.

**Input commands** (`<root>` = `morseflow-sim/<site>/<room>/<board_id>`):

| Topic | Payload | Drives |
|---|---|---|
| `<root>/in/rfid/<port>` | `{"state": "no_card" \| "correct" \| "wrong" \| "invalid"}` | the two status lines, per `correct_signal` and `wrong_signal` (`invalid` = both asserted) |
| `<root>/in/switch/<port>` | `{"active": true}`; for a dual-switch port add `"signal": "a" \| "b"` | the input pin, honouring `active_value` and pull. Also used for reed switches such as the cross drop |
| `<root>/in/candle/<port>` | `{"sensor_active": true}` | the IR lit-detected pin (active-low handled by the launcher) |
| `<root>/in/tof/<port>` | `{"distance_mm": 245}` or `{"out_of_range": true}` | the fake VL53L0X `.range` (65535 for out of range) |
| `<root>/in/dial` | `{"angle_degrees": 180.0, "rate_dps": 120}` (angle 0 to 359.99; rate optional) | the target angle; the launcher animates the fake AS5600 towards it (converted to a raw 12-bit value) |
| `<root>/in/book/<n>` | `{"state": "in" \| "out" \| "between" \| "both"}` (n = 1 to 10) | the bookshelf matrix wiring model |
| `<root>/in/port/<n>` | `{"a": 0 \| 1, "b": 0 \| 1}` | raw signal levels, for anything not modelled above |

**Fault commands:**

| Topic | Payload | Effect |
|---|---|---|
| `<root>/fault/offline` | `{"mode": "crash" \| "power", "enabled": true}` | `crash`: kill the process (Last Will immediately). `power`: freeze it (Last Will after about 45 s). `enabled: false` resumes or restarts the board |
| `<root>/fault/network` | `{"enabled": true, "duration_ms": 10000}` | cuts the connection for a period, then the firmware's normal reconnect logic takes over |
| `<root>/fault/tof/<port>` | `{"enabled": true}` | sensor missing (status `error`, retried every 5 s) |
| `<root>/fault/dial` | `{"enabled": true}` | doorknob sensor error |
| `<root>/fault/stuck/<port>` | `{"a": 0 \| 1 \| null, "b": 0 \| 1 \| null}` | holds an input pin at a level whatever the inputs say; `null` releases it |

A malformed-command test needs no fault topic: publish bad JSON to the board's normal `cmd/` topic on the virtual broker.

**Launcher control** (pseudo-board `_launcher`):

| Topic | Payload | Effect |
|---|---|---|
| `morseflow-sim/<site>/<room>/_launcher/cmd` | `{"start": "mb-005"}`, `{"stop": "mb-005"}`, `{"restart": "mb-005"}`, `{"reload_configs": true}` | process control; `reload_configs` re-reads the board configs after the firmware repo is refreshed |
| `morseflow-sim/<site>/<room>/_launcher/status` (retained) | which boards exist and whether each process is running | read by the panel |
| `morseflow-sim/<site>/<room>/_launcher/log` | rejected commands and launcher messages | debugging |

**Panel state** (so the panel redraws correctly after a reload): the launcher publishes a retained `<root>/view/inputs` whenever a simulated input or fault changes, in the same shape as the `in/` payloads, for example `{"rfid": {"3": "correct"}, "switch": {"7a": true}, "tof": {"1": 245}, "dial": 180.0, "books": {"4": "out"}, "faults": {"tof/1": true}}`.

**Output topics**, published by the launcher for each running board:

| Topic | Retained | Payload |
|---|---|---|
| `<root>/view/outputs` | yes | every output's current state, for example `{"lock 12": {"name": "lock 12", "kind": "lock", "port": 6, "value": false}}`; cleared when the board or launcher stops |
| `<root>/view/fired` | no | one message per change: the same fields, plus `key` (its name in `view/outputs`), `at` (seconds since 1970) and, when something turns off, `ms` (how long it was on). Audio changes carry `command` |

`kind` is `knocker`, `led`, `lock`, `cross_drop`, `candle`, `output`, `clock`, `audio`, `relay` or `power`. `value` is true or false, except: `led` is `[red, green, blue]` whatever the LED's wiring order; `clock` maps each lit number to its colour; `audio` is `{"track": n, "volume": n}`, either of which may be null. `port` is null for audio, relay and power. Changes made while the launcher has no broker connection are dropped; the retained view is sent again on reconnecting.

**Defaults at launch:** RFID `no_card` (both lines low); switches inactive (pull-up pins high); candle IR sensors idle (**pin driven high**); ToF far (above the near threshold, for example 1000 mm); dial 0 degrees; books `in` (confirmed: the real shelf starts with all books in); no faults. A malformed-command or burst test needs no fault topic (4.4).

**Scripted tests** use exactly these topics: publish to `in/...`, then assert on the board's normal `status`, `state` and `event` topics.

### 9.4 Room monitor

**Role.** Read-only observer of one broker, plus an output commander. Connects to whichever broker it is configured for; the broker is the only difference between watching the virtual and the real room.

**Broker profiles.**

| Profile | Host | Notes |
|---|---|---|
| virtual | `localhost` | local Mosquitto on the development Mac |
| real | `cmcm.local`, falling back to `cmcm` (Tailscale) | credentials needed once the in-room broker requires a password |

The active profile is always shown in a banner, visually distinct for virtual and real.

**Subscribes to** `morseflow/<site>/<room>/+/status`, `.../state`, `.../event`, and optionally `.../cmd/#` so it can show what Node-RED has told boards to do. It never publishes to a board's `status`, `state` or `event` topics, and never to the sim namespace.

**Display rules** (everything comes from published MQTT messages, so virtual and real look the same):
- Board health from `status`: online, and a heartbeat age. Proposed: "stale" after 45 s without a status message (30 s interval plus margin), "offline" on the Last Will payload or after about 75 s. Thresholds to tune.
- Props and sensors from `state` (`ports`, `switches`, `candles`, `tof_sensors`, `latch_locks`, `doorknob`, `bookshelf`, `sequence`, `demon_seals`).
- Very short pulses (latch pulse about 24 to 100 ms, knocks about 120 ms) are drawn from `latch_lock` events and `cmd` messages, because state snapshots can miss them.
- The clock face shows lit positions and colour from state, not every pixel.
- Audio shows a "playing" indicator from the last command (track and volume); the firmware never reports playback state, so it clears only on `stop` or the next track.

**Commands it can send** (same topics and payloads as sections 4.4 and 6): latch lock open with optional duration; demon LED colour and off; knock and knock sequences; candle on and off; clock face numbers; audio volume, track and stop; generic port outputs (set, pulse); switched 5V and relay; `cmd/status` refresh; doorknob reset and config; `sequence` stop.

**Safeguards.**
- Commands sit behind an **armed** toggle, off by default. It re-disarms automatically after **5 minutes** with no command sent.
- Extra confirmation for switched 5V off, which resets every PIB on that board.
- Fixed client ID `room-monitor` (add a suffix if more than one monitor may run at once). Never a board ID, since a duplicate ID disconnects the existing client.

**Event log.** The monitor keeps the **last 1,000 events** in memory (all event types, with arrival time and board). It is lost on restart. It is for debugging only; game results and timings are logged to SQLite by Node-RED.

**Implementation.** Python, like the launcher, so the two can share code (topic building and board-config reading).

**Out of scope.** Simulating or overriding inputs, game logic, and persistent logging. Overriding real inputs is deferred to the game engine.

**Views.** By board first (eight ports per board, power and relay, heartbeat). By room later; the per-prop config carries optional `room` and `position` fields from day one, unused at first.

**Relationship to the engineering interface.** The monitor covers most of the engineering requirements: device status, heartbeats, current sensor readings, manual device control and fault diagnosis. Because it does not depend on Node-RED, it still works when Node-RED is down. Whether it replaces a Node-RED engineering dashboard is a later decision.

## 10. Exclusions and drift check [proposed]

**`exclusions.yaml`** lists anything in the firmware the virtual room should deliberately ignore. Initial contents:
- `firmware/pib/rfid_reader` (PIB-side firmware; the virtual room reproduces only its two status lines)
- `firmware/pib/epaper_display`, `alter_display`, `temple_display` (separate network devices, possible later phase)
- `firmware/pib/door_knob_puzzle`, `firmware/pib/tof_sensor` (superseded by the Morseboard versions)
- `References/`, `test_scripts/`, `firmware/downloads/`

**Drift check** (run after refreshing the repo): compares the current firmware against the list the virtual room supports and reports, ignoring exclusions:
1. Config keys or port types that exist in the firmware but have no fake or UI.
2. New or removed `cmd/` topics, event types or `mode` values.
3. New imports from `machine`, `time` and friends that the fakes do not cover.
4. Board configs added, removed or changed.

## 11. Doc and code differences found

1. `docs/mqtt.md` lists only the generic commands; the real set is larger (section 4.4).
2. `docs/cmcm/mqtt-topics.md` shows the `tof` event without `sensors` and `previous_*` fields that the code adds.
3. The same file's audio topic is written with a `<board-id>` placeholder, unlike the others.
4. `state.demon_seals` appears on every board (section 4.2).
5. `docs/cmcm/mqtt-topics.md` says MB-003 caps latch pulses at 25 ms; that is right for MB-003, but the global default is 100 ms.
6. `docs/cmcm/boards.md` says MB-006 reserves ports 1 to 4; the code also reserves port 5 for the doorknob (section 5).
7. `docs/cmcm/boards.md` says the MB-004 clock is on port 1 at 2 Hz; the config has it on **port 8** at **0.25 Hz** (`cycle_hz` 0.25).
8. The bookshelf event example in `mqtt-topics.md` shows `books: []`; the code sends all ten books.
9. `board-status-log.md` entries are dated observations and some are out of date (for example, MB-010 doll readers on ports 1 to 3, and the cross-on-symbols sensor on port 4); the current config uses ports 5 to 7 and port 8.

## 12. Not yet read

- `hardware.py`: the NeoPixel clock-face and knocker internals (colour order handling, pin-test details) and the demon-knocker `knock` and `set_pixel` code were only skimmed.
- `vl53l0x.py` (not needed: it is replaced by a shadow module) and the standalone `firmware/pib/` code (out of scope).
- Behaviour on real hardware: the robustness problems in 4.4 are reproduced against a fake socket only.

Read since v0.5: `mqtt_client.py`, `doorknob.py`, `bookshelf.py`, the ToF, RFID, switch, candle and latch-lock classes, `ethernet.py`, `debug.py`, `onboard_led.py`, all stub configs and the end of `mb_010`, plus `boards.md`, `test-plan.md` and `board-status-log.md`.

## 13. Decisions

### Recorded
1. Scope of first build: shared Morseboard firmware only (`firmware/morseboard/`, `mb_001` to `mb_010`).
2. The virtual room runs the real firmware under Python with fake hardware, one process per board.
3. A separate read-only **room monitor** shows either room depending on the broker. It sends output commands but never simulates inputs.
4. Input simulation exists only in the virtual room's control panel and sim channel.
5. Brokers: virtual is `localhost` on the Mac; real is `cmcm.local` (or `cmcm` over Tailscale). The virtual broker is never run on the cmcm machine.
6. Overriding real inputs is left for later, in the game engine.
7. Stub boards (mb-005, 008, 009) are included in the virtual room, as they will exist in the room later.
8. The virtual speaker only indicates that sound is playing; it makes no sound.
9. The room monitor is written in Python.
10. The monitor's armed toggle re-disarms after 5 minutes of inactivity.
11. The monitor's event log is the last 1,000 events, in memory.
12. The sim control topic layout (9.3) is approved.
13. The real bookshelf's resting state is all books `in`.

### Still open
1. Whether the monitor replaces a Node-RED engineering dashboard. Expected to, but deliberately deferred until the monitor exists.

### Parked
1. Firmware MQTT robustness problems (4.4): fix later.
