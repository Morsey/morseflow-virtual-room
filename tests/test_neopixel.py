import pytest

from machine import Pin
from neopixel import NeoPixel, reset_pixels, sim_pixels

RED, BLUE, OFF = (255, 0, 0), (0, 0, 255), (0, 0, 0)


def make_strip(pin_id=3, count=2):
    return NeoPixel(Pin(pin_id, Pin.OUT), count)


def test_nothing_shown_before_write():
    strip = make_strip()
    strip[0] = RED
    assert sim_pixels(3) == []


def test_write_shows_all_pixels():
    strip = make_strip()
    strip[1] = RED
    strip.write()
    assert sim_pixels(3) == [OFF, RED]


def test_later_changes_wait_for_the_next_write():
    strip = make_strip()
    strip[0] = RED
    strip.write()
    strip[0] = BLUE
    assert sim_pixels(3) == [RED, OFF]
    strip.write()
    assert sim_pixels(3) == [BLUE, OFF]


def test_bad_index_is_rejected():
    with pytest.raises(IndexError):
        make_strip(count=2)[2] = RED


def test_returned_list_is_a_copy():
    make_strip().write()
    sim_pixels(3).clear()
    assert sim_pixels(3) == [OFF, OFF]


def test_pins_are_independent():
    first, second = make_strip(pin_id=3), make_strip(pin_id=5)
    first[0] = RED
    second[0] = BLUE
    first.write()
    second.write()
    assert (sim_pixels(3)[0], sim_pixels(5)[0]) == (RED, BLUE)


def test_reset():
    make_strip().write()
    reset_pixels()
    assert sim_pixels(3) == []
