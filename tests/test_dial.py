import pytest

import machine
from machine import I2C, Pin
from virtualroom.launcher.dial import Dial

TICK = 0.01


def reading():
    """The angle as the firmware would read it."""
    data = I2C(1, sda=Pin(10), scl=Pin(11)).readfrom_mem(0x36, 0x0C, 2)
    return int.from_bytes(data, "big") * 360 / 4096


def turn_fully(dial):
    """Advance until it stops; returns every angle passed through."""
    angles = []
    for _ in range(100000):
        before = dial.angle
        dial.advance(TICK)
        if dial.angle == before:
            return angles
        angles.append(dial.angle)
    pytest.fail("never stopped")


def total_travel(start, angles):
    """Degrees moved, positive for a rising angle."""
    previous, total = start, 0.0
    for angle in angles:
        total += (angle - previous + 180) % 360 - 180
        previous = angle
    return total


def dial_at(angle, sign=1):
    dial = Dial(sign)
    if angle:
        dial.turn(angle, 1000)
        turn_fully(dial)
    return dial


@pytest.mark.parametrize(
    "start, target, direction, travel",
    [
        (0, 90, None, 90),
        (0, 270, None, -90),  # shortest way, past zero
        (350, 10, None, 20),
        (10, 350, None, -20),
        (0, 180, None, 180),  # equal both ways: cw
        (0, 90, "cw", 90),
        (0, 90, "ccw", -270),
        (180, 90, "cw", 270),
        (90, 180, "ccw", -270),
        (45, 45, "cw", 0),
        (45, 45, "ccw", 0),
    ],
)
def test_turns_the_right_way(start, target, direction, travel):
    dial = dial_at(start)
    dial.turn(target, 120, direction)
    angles = turn_fully(dial)
    assert total_travel(start, angles) == pytest.approx(travel)
    assert dial.angle == target
    assert reading() == pytest.approx(target, abs=0.1)


@pytest.mark.parametrize(
    "direction, travel", [("cw", -270), ("ccw", 90), (None, 90)]
)
def test_direction_follows_the_boards_clockwise_sign(direction, travel):
    dial = dial_at(0, sign=-1)
    dial.turn(90, 120, direction)
    assert total_travel(0, turn_fully(dial)) == pytest.approx(travel)


def test_half_turn_without_direction_is_cw_whatever_the_sign():
    dial = dial_at(0, sign=-1)
    dial.turn(180)
    assert total_travel(0, turn_fully(dial)) == pytest.approx(-180)


@pytest.mark.parametrize("rate", [40, 120, 600])
def test_moves_at_the_given_rate(rate):
    dial = Dial()
    dial.turn(100, rate)
    for _ in range(10):
        dial.advance(TICK)
    assert dial.angle == pytest.approx(rate * 0.1)


def test_a_long_stall_does_not_make_it_jump():
    dial = Dial()
    dial.turn(170, 1000)
    dial.advance(5)
    assert dial.angle == pytest.approx(50)


def test_a_new_turn_replaces_the_old_from_where_it_is():
    dial = Dial()
    dial.turn(100, 1000)
    dial.advance(0.05)
    dial.turn(20, 120)
    angles = turn_fully(dial)
    assert angles[0] < 50
    assert dial.angle == 20


def test_reports_about_four_times_a_second_and_at_the_end():
    dial = Dial()
    dial.turn(120, 120)  # takes one second
    reports = [dial.advance(TICK) for _ in range(110)]
    assert 4 <= sum(reports) <= 5
    assert dial.angle == 120
    last = max(i for i, reported in enumerate(reports) if reported)
    assert 99 <= last <= 100


def test_still_dial_reports_nothing():
    assert Dial().advance(TICK) is False


def test_starts_at_zero():
    machine.sim_set_dial_angle(90)
    Dial()
    assert reading() == 0


@pytest.mark.parametrize(
    "arguments",
    [(-1,), (360,), (90, 0), (90, -5), (90, 1001), (90, 120, "up"), (float("nan"),)],
)
def test_bad_turns_are_rejected(arguments):
    with pytest.raises(ValueError):
        Dial().turn(*arguments)
