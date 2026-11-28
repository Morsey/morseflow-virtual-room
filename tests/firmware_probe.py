"""Runs one board's real hardware code and changes its inputs.

Used by test_firmware_inputs.py in a separate process, because the firmware's
config can only be loaded once. Nothing connects to a broker.
"""

import sys
import threading
from pathlib import Path

from virtualroom.launcher import board_process

board, firmware_dir = sys.argv[1], Path(sys.argv[2])
_app, inputs = board_process.prepare(board, firmware_dir, 1883)

import config
from hardware import MorseboardHardware
from machine import idle
from time import ticks_diff, ticks_ms

hardware = MorseboardHardware()
hardware.safe_defaults()
events = []


def run(milliseconds, until=lambda: False):
    start = ticks_ms()
    while ticks_diff(ticks_ms(), start) < milliseconds and not until():
        hardware.update(ticks_ms())
        events.extend(hardware.consume_events())
        idle()


def expect(kind, matches, change, limit_ms=3000):
    """Make a change and wait for the firmware to report it."""
    events.clear()
    change()
    found = lambda: any(k == kind and matches(data) for k, data in events)
    run(limit_ms, found)
    assert found(), "no matching {} event; saw {}".format(kind, events)


# 1. At the defaults, nothing is happening.
run(1000)
assert {kind for kind, _ in events} <= {"tof"}, events
state = hardware.state()
assert all(r["rfid"] == "no_card" for r in state["demon_seals"]["readers"])
assert not any(c["sensor_active"] for c in state["candles"])
assert not any(s["active"] for s in state["switches"])
if "bookshelf" in state:
    assert state["bookshelf"]["ready"]
    assert {b["state"] for b in state["bookshelf"]["books"]} == {"in"}

# 2. Each input in turn, changed and then put back.
changed = 0
for port in range(1, 9):
    kind = inputs.port_type(port)
    if kind == "rfid_input":
        for value in ("correct", "wrong", "invalid", "no_card"):
            expect("rfid", lambda d: (d["port"], d["rfid"]) == (port, value),
                   lambda: inputs.set_rfid(port, value))
            changed += 1
    elif kind in ("switch_input", "cross_drop"):
        for value in (True, False):
            expect("switch", lambda d: (d["port"], d.get("active")) == (port, value),
                   lambda: inputs.set_switch(port, value))
            changed += 1
    elif kind == "dual_switch_input":
        for signal in ("a", "b"):
            for value in (True, False):
                expect(
                    "switch",
                    lambda d: [(c["signal"], c["active"]) for c in d.get("changes", [])]
                    == [(signal, value)],
                    lambda: inputs.set_switch(port, value, signal),
                )
                changed += 1
    elif kind == "candle":
        for value in (True, False):
            expect("candle", lambda d: (d["port"], d["sensor_active"]) == (port, value),
                   lambda: inputs.set_candle(port, value))
            changed += 1

if inputs.shelf is not None:
    for book in range(1, 11):
        expect("bookshelf", lambda d: (d["book"], d["state"]) == (book, "out"),
               lambda: inputs.set_book(book, "out"))
        changed += 1
    for value in ("between", "both", "in"):
        expect("bookshelf", lambda d: (d["book"], d["state"]) == (10, value),
               lambda: inputs.set_book(10, value))
        changed += 1

if inputs.dial is not None:
    # The board's own combination, turned as a player would.
    steps = config.DOORKNOB_PUZZLE["sequence"]
    threading.Thread(target=inputs.dial.run, args=(lambda: None,), daemon=True).start()
    # First move off the starting angle, so step 1 can arrive turning its way.
    moves = [((steps[0]["target"] - 30) % 360, "ccw")]
    moves += [(step["target"], step["direction"]) for step in steps]
    events.clear()
    for angle, direction in moves:
        inputs.set_dial(angle, 600, direction)
        run(4000, lambda: inputs.dial.angle == angle)
        run(200)  # let the firmware read the final angle
    reasons = [data["reason"] for kind, data in events if kind == "doorknob"]
    assert "success" in reasons, reasons
    changed += 1

# 3. Sensor faults and stuck pins, as the firmware sees them.
for port in range(1, 9):
    kind = inputs.port_type(port)
    if kind == "tof":
        for broken, status in ((True, "error"), (False, "ready")):
            # After an error the firmware only retries every 5 seconds.
            expect("tof", lambda d: (d["port"], d["status"]) == (port, status),
                   lambda: inputs.faults.set_tof(port, broken), 8000)
            changed += 1
    elif kind == "switch_input":
        signal, settings = inputs._switch(port, None)
        on = 1 if settings.get("active_value", 0) else 0
        expect("switch", lambda d: d.get("active") is True,
               lambda: inputs.faults.set_stuck(port, {signal: on}))
        events.clear()
        inputs.set_switch(port, False)  # cannot move a stuck pin
        run(300)
        assert not [k for k, _ in events if k == "switch"], events
        expect("switch", lambda d: d.get("active") is False,
               lambda: inputs.faults.set_stuck(port, {signal: None}))
        changed += 1
if inputs.dial is not None:
    for broken, reason in ((True, "error"), (False, "recovered")):
        expect("doorknob", lambda d: d["reason"] == reason,
               lambda: inputs.faults.set_dial(broken))
        changed += 1

print("{} ok: {} input changes reported".format(config.BOARD_ID, changed))
