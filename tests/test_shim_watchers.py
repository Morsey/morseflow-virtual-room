"""The fake hardware tells a watcher what the firmware drives."""

import machine
import neopixel
import sim_uart
from machine import UART, Pin


def watch_pins():
    seen = []
    machine.sim_watch_pins(lambda pin_id, level: seen.append((pin_id, level)))
    return seen


def test_output_writes_are_reported():
    seen = watch_pins()
    pin = Pin(4, Pin.OUT)
    pin.value(1)
    pin.value(0)
    assert seen == [(4, 0), (4, 1), (4, 0)]


def test_a_pin_made_with_a_level_reports_only_that_level():
    Pin(4).value(1)  # stored, but not yet an output
    seen = watch_pins()
    Pin(4, Pin.OUT, value=0)
    assert seen == [(4, 0)]


def test_inputs_are_not_reported():
    seen = watch_pins()
    pin = Pin(4, Pin.IN)
    pin.value(1)
    pin.sim_drive(1)
    assert seen == []


def test_pixels_are_reported_when_written():
    seen = []
    neopixel.sim_watch_pixels(lambda pin_id, colours: seen.append((pin_id, colours)))
    pixels = neopixel.NeoPixel(Pin(5), 2)
    pixels[1] = (1, 2, 3)
    assert seen == []
    pixels.write()
    assert seen == [(5, [(0, 0, 0), (1, 2, 3)])]


def test_audio_commands_are_reported_and_junk_is_not():
    seen = []
    sim_uart.sim_watch_audio(lambda *command: seen.append(command))
    uart = UART(0, 9600, tx=Pin(0), rx=Pin(1))
    uart.write(bytes([0x7E, 0xFF, 6, 3, 0, 0, 5, 0xFE, 0xF3, 0xEF]))  # play 5
    uart.write(b"junk")
    assert seen == [(0, "play_track", 5)]


def test_resetting_stops_watching():
    seen = watch_pins()
    machine.reset_pins()
    Pin(4, Pin.OUT)
    assert seen == []
