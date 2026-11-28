import pytest

from machine import Pin, reset_pins


@pytest.mark.parametrize(
    "pull, expected", [(None, 0), (Pin.PULL_UP, 1), (Pin.PULL_DOWN, 0)]
)
def test_undriven_input_follows_pull(pull, expected):
    assert Pin(2, Pin.IN, pull).value() == expected


@pytest.mark.parametrize("pull", [None, Pin.PULL_UP, Pin.PULL_DOWN])
@pytest.mark.parametrize("level", [0, 1])
def test_driven_level_overrides_pull(pull, level):
    pin = Pin(2, Pin.IN, pull)
    pin.sim_drive(level)
    assert pin.value() == level


def test_releasing_a_pin_restores_the_pull():
    pin = Pin(2, Pin.IN, Pin.PULL_UP)
    pin.sim_drive(0)
    pin.sim_drive(None)
    assert pin.value() == 1


def test_sim_drive_rejects_other_levels():
    with pytest.raises(ValueError):
        Pin(2).sim_drive(2)


@pytest.mark.parametrize("level, expected", [(1, 1), (0, 0), (True, 1), (False, 0)])
def test_output_remembers_level(level, expected):
    pin = Pin(2, Pin.OUT)
    pin.value(level)
    assert pin.value() == expected


def test_output_ignores_driven_level():
    pin = Pin(2, Pin.OUT, value=1)
    pin.sim_drive(0)
    assert pin.value() == 1


def test_value_in_constructor_and_init():
    pin = Pin(2, Pin.OUT, value=1)
    assert pin.value() == 1
    pin.init(Pin.OUT, value=0)
    assert pin.value() == 0


def test_init_without_value_keeps_output_level():
    pin = Pin(2, Pin.OUT, value=1)
    pin.init(Pin.OUT)
    assert pin.value() == 1


def test_remoding_like_the_bookshelf_scan():
    row = Pin(5, Pin.OUT, value=0)
    row.init(Pin.IN, Pin.PULL_DOWN)
    assert row.value() == 0
    row.sim_drive(1)
    assert row.value() == 1
    row.init(Pin.OUT, value=0)
    assert row.value() == 0


def test_writing_an_input_only_takes_effect_as_output():
    pin = Pin(2, Pin.IN)
    pin.value(1)
    assert pin.value() == 0
    pin.init(Pin.OUT)
    assert pin.value() == 1


def test_init_without_mode_keeps_mode():
    pin = Pin(2, Pin.OUT, value=1)
    pin.init(value=0)
    pin.sim_drive(1)
    assert pin.value() == 0


def test_init_without_pull_removes_pull():
    pin = Pin(2, Pin.IN, Pin.PULL_UP)
    pin.init(Pin.IN)
    assert pin.value() == 0


def test_objects_with_the_same_id_share_state():
    first = Pin(2, Pin.IN, Pin.PULL_UP)
    second = Pin(2)  # looking it up must not reconfigure it
    assert second.value() == 1
    second.sim_drive(0)
    assert first.value() == 0


def test_different_ids_are_independent():
    Pin(2, Pin.OUT, value=1)
    assert Pin(3, Pin.OUT).value() == 0


@pytest.mark.parametrize("pin_id", ["LED", "WL_GPIO0", 25])
def test_string_and_number_ids(pin_id):
    pin = Pin(pin_id, Pin.OUT)
    pin.value(1)
    assert pin.value() == 1


def test_reset_pins_forgets_state():
    Pin(2, Pin.OUT, value=1)
    reset_pins()
    assert Pin(2).value() == 0


def test_outside_level_can_come_from_a_function():
    level = [0]
    pin = Pin(2, Pin.IN, Pin.PULL_UP)
    pin.sim_drive(lambda: level[0])
    assert pin.value() == 0
    level[0] = 1
    assert pin.value() == 1
    pin.init(Pin.OUT, value=0)  # an output ignores the outside level
    assert pin.value() == 0
