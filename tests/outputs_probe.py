"""Runs one board's real hardware code, fires every output and checks the report.

Used by test_firmware_outputs.py in a separate process, because the firmware's
config can only be loaded once. Nothing connects to a broker.
"""

import sys
from pathlib import Path

from virtualroom.launcher import board_process
from virtualroom.launcher.outputs import BoardOutputs

board, firmware_dir = sys.argv[1], Path(sys.argv[2])
board_process.prepare(board, firmware_dir, 1883)

import config
import machine
import neopixel
import pins
import sim_uart
from hardware import MorseboardHardware
from time import ticks_diff, ticks_ms

changes = []
outputs = BoardOutputs(config, pins, changes.append)
machine.sim_watch_pins(outputs.pin_written)
neopixel.sim_watch_pixels(outputs.pixels_written)
sim_uart.sim_watch_audio(outputs.audio_sent)

hardware = MorseboardHardware()
hardware.safe_defaults()


def run(milliseconds):
    start = ticks_ms()
    while ticks_diff(ticks_ms(), start) < milliseconds:
        hardware.update(ticks_ms())
        machine.idle()


def fire(action, wait_ms=0):
    """Returns the changes an action causes."""
    changes.clear()
    action()
    run(wait_ms)
    return list(changes)


def values(found, name):
    return [c["value"] for c in found if c["name"] == name]


def pulse(found, name, low, high):
    assert values(found, name) == [True, False], (name, found)
    length = [c for c in found if c["name"] == name][-1]["ms"]
    assert low <= length <= high, (name, length)


# Nothing is listed as on after boot except switched 5V.
run(200)
on = [o["name"] for o in outputs.view().values() if o["value"] is True]
assert on in ([], ["switched 5V"]), on

fired = 1
assert values(fire(lambda: hardware.set_relay(True)), "relay") == [True]

for port, settings in config.DEMON_KNOCKER_PORTS.items():
    number = settings["knocker"]
    name = "knocker {}".format(number)
    command = {"knock_ms": 120, "pixel": [10, 20, 30]}
    found = fire(
        lambda: hardware.command_demon_knocker(number, command, ticks_ms()), 300
    )
    pulse(found, name, 100, 250)
    # A pixel sent with a knock lights only for the knock.
    assert values(found, name + " LED") == [[10, 20, 30], [0, 0, 0]], found
    fired += 1

for settings in config.LATCH_LOCK_PORTS.values():
    for signal in "ab":
        lock = settings.get("signal_{}_lock".format(signal))
        if lock is not None:
            found = fire(
                lambda: hardware.command_latch_lock(str(lock), {"open": True}, ticks_ms()),
                200,
            )
            limit = settings.get("max_pulse_ms", config.LATCH_LOCK_MAX_PULSE_MS)
            # A Mac's timers can run late.
            pulse(found, "lock {}".format(lock), 10, limit + 60)
            fired += 1

for port, settings in config.CANDLE_PORTS.items():
    command = {"on": True, "duration_ms": 100}
    found = fire(lambda: hardware.command_port(port, command, ticks_ms()), 250)
    pulse(found, settings["prop"], 80, 230)
    fired += 1

for port, settings in config.CROSS_DROP_PORTS.items():
    command = {"drop": True, "duration_ms": 100}
    found = fire(lambda: hardware.command_port(port, command, ticks_ms()), 250)
    pulse(found, settings["prop"], 80, 230)
    fired += 1

for port, settings in config.OUTPUT_PORTS.items():
    name = settings["signal_a"]
    found = fire(lambda: hardware.command_port(port, {name: True}, ticks_ms()))
    assert values(found, name) == [True], found
    fired += 1

for port, settings in config.NEOPIXEL_CHASE_PORTS.items():
    if settings.get("segments"):
        # A strip: one section lights its own pixels, numbered from 1.
        command = {"numbers_on": [1], "color": [1, 2, 3]}
        found = fire(lambda: hardware.command_port(port, command, ticks_ms()))
        lit = {str(index + 1): [1, 2, 3] for index in settings["segments"][0]}
        assert found[-1]["value"] == lit, found
        assert found[-1]["kind"] == "strip", found
        assert found[-1]["count"] == settings["pixel_count"], found
        # An effect keeps redrawing by itself.
        start = {"rainbow": "start"}
        found = fire(lambda: hardware.command_port(port, start, ticks_ms()), 300)
        assert len(found) > 3, found
        off = {"all_off": True}
        found = fire(lambda: hardware.command_port(port, off, ticks_ms()), 100)
        assert found[-1]["value"] == {}, found
        fired += 1
        continue
    command = {"numbers_on": [1, 12], "color": [1, 2, 3]}
    found = fire(lambda: hardware.command_port(port, command, ticks_ms()))
    assert found[-1]["value"] == {"1": [1, 2, 3], "12": [1, 2, 3]}, found
    fired += 1

if getattr(config, "DFPLAYER_ENABLED", True):
    found = fire(lambda: hardware.command_audio({"play_track": 2}))
    assert [c["command"] for c in found] == ["play_track 2"], found
    fired += 1

print("{} ok: {} outputs reported".format(config.BOARD_ID, fired))
