import types

import pytest

from machine import Pin
from virtualroom.launcher.inputs import PORT_TYPES, BoardInputs

# The firmware's (signal A, signal B) pins for ports 1 to 8 (spec 5).
PORT_PINS = ((2, 3), (4, 5), (6, 7), (8, 9), (10, 11), (12, 26), (13, 27), (14, 28))


def make_inputs(**settings):
    config = types.SimpleNamespace(**{name: {} for name, _ in PORT_TYPES})
    config.CANDLE_SENSOR_TRIGGER_VALUE = 0
    config.__dict__.update(settings)
    return BoardInputs(config, PORT_PINS)


def levels(port):
    """What the firmware would read on a port's two pins, set up as inputs."""
    return tuple(Pin(pin, Pin.IN).value() for pin in PORT_PINS[port - 1])


@pytest.mark.parametrize(
    "state, a, b",
    [("no_card", 0, 0), ("correct", 0, 1), ("wrong", 1, 0), ("invalid", 1, 1)],
)
def test_rfid_with_correct_on_b(state, a, b):
    inputs = make_inputs(
        RFID_INPUT_PORTS={1: {"correct_signal": "b", "wrong_signal": "a"}}
    )
    inputs.set_rfid(1, state)
    assert levels(1) == (a, b)


def test_rfid_signals_default_to_correct_on_a():
    inputs = make_inputs(RFID_INPUT_PORTS={1: {}})
    inputs.set_rfid(1, "correct")
    assert levels(1) == (1, 0)


@pytest.mark.parametrize("pull", [Pin.PULL_UP, Pin.PULL_DOWN, None])
@pytest.mark.parametrize("active_value", [0, 1])
@pytest.mark.parametrize("signal", ["a", "b"])
def test_switch_follows_active_value_whatever_the_pull(pull, active_value, signal):
    inputs = make_inputs(
        SWITCH_INPUT_PORTS={2: {"signal": signal, "active_value": active_value}}
    )
    pin = Pin(PORT_PINS[1]["ab".index(signal)], Pin.IN, pull)
    inputs.set_switch(2, True)
    assert pin.value() == active_value
    inputs.set_switch(2, False)
    assert pin.value() == 1 - active_value


def test_dual_switch_sets_one_signal_at_a_time():
    inputs = make_inputs(
        DUAL_SWITCH_INPUT_PORTS={7: {"a": {"active_value": 0}, "b": {"active_value": 1}}}
    )
    inputs.apply_defaults()
    assert levels(7) == (1, 0)
    inputs.set_switch(7, True, "b")
    assert levels(7) == (1, 1)


def test_cross_drop_reed_is_signal_b():
    inputs = make_inputs(CROSS_DROP_PORTS={8: {"active_value": 0}})
    inputs.set_switch(8, True)
    assert Pin(28, Pin.IN, Pin.PULL_UP).value() == 0


@pytest.mark.parametrize("trigger", [0, 1])
def test_candle_sensor(trigger):
    inputs = make_inputs(CANDLE_PORTS={1: {}}, CANDLE_SENSOR_TRIGGER_VALUE=trigger)
    inputs.set_candle(1, True)
    assert levels(1)[1] == trigger
    inputs.set_candle(1, False)
    assert levels(1)[1] == 1 - trigger


def test_defaults_cover_every_input_type():
    inputs = make_inputs(
        CANDLE_PORTS={1: {}},
        RFID_INPUT_PORTS={2: {}},
        SWITCH_INPUT_PORTS={3: {"active_value": 1}},
        CROSS_DROP_PORTS={4: {}},
        DUAL_SWITCH_INPUT_PORTS={6: {}},
    )
    inputs.apply_defaults()
    assert levels(1)[1] == 1  # candle sensor idle
    assert levels(2) == (0, 0)  # no card
    assert levels(3)[0] == 0  # inactive, as active is 1
    assert levels(4)[1] == 1
    assert levels(6) == (1, 1)


def test_defaults_leave_outputs_alone():
    make_inputs(LATCH_LOCK_PORTS={5: {}}).apply_defaults()
    assert levels(5) == (0, 0)
    assert levels(1) == (0, 0)


def test_earlier_port_type_wins():
    inputs = make_inputs(CANDLE_PORTS={1: {}}, RFID_INPUT_PORTS={1: {}, 2: {}})
    assert inputs.port_type(1) == "candle"
    assert inputs.port_type(2) == "rfid_input"
    assert inputs.port_type(3) == "output"


def test_bookshelf_and_dial_reserve_ports():
    inputs = make_inputs(
        BOOKSHELF_MATRIX={}, DOORKNOB_PUZZLE={}, RFID_INPUT_PORTS={1: {}}
    )
    # An empty dictionary means "not fitted", as in the firmware.
    assert inputs.port_type(1) == "rfid_input"
    inputs = make_inputs(
        BOOKSHELF_MATRIX={"prop": "bookshelf"},
        DOORKNOB_PUZZLE={"prop": "door_knob"},
        RFID_INPUT_PORTS={1: {}},
    )
    assert [inputs.port_type(n) for n in range(1, 7)] == ["reserved"] * 5 + ["output"]


@pytest.mark.parametrize(
    "call",
    [
        lambda i: i.set_rfid(2, "correct"),  # a candle port
        lambda i: i.set_rfid(1, "maybe"),
        lambda i: i.set_rfid(9, "correct"),
        lambda i: i.set_rfid(0, "correct"),
        lambda i: i.set_switch(1, True),  # not a switch
        lambda i: i.set_switch(3, True),  # dual switch without a signal
        lambda i: i.set_switch(4, True, "a"),  # switch is on b
        lambda i: i.set_candle(1, True),
        lambda i: i.set_book(1, "out"),  # no bookshelf
    ],
)
def test_inputs_the_board_does_not_have_are_rejected(call):
    inputs = make_inputs(
        RFID_INPUT_PORTS={1: {}},
        CANDLE_PORTS={2: {}},
        DUAL_SWITCH_INPUT_PORTS={3: {}},
        SWITCH_INPUT_PORTS={4: {"signal": "b"}},
    )
    with pytest.raises(ValueError):
        call(inputs)
