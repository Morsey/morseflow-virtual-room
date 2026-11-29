import io
import json
import queue
import types

import pytest

import machine
from machine import Pin
from virtualroom.launcher import sim_commands
from virtualroom.launcher.inputs import PORT_TYPES, BoardInputs
from virtualroom.launcher.sim_commands import apply_command, serve

PORT_PINS = ((2, 3), (4, 5), (6, 7), (8, 9), (10, 11), (12, 26), (13, 27), (14, 28))


@pytest.fixture
def inputs():
    """Port 1 RFID, 2 switch, 3 dual switch, 4 candle, 5 ToF, 8 cross drop."""
    config = types.SimpleNamespace(**{name: {} for name, _ in PORT_TYPES})
    config.CANDLE_SENSOR_TRIGGER_VALUE = 0
    config.RFID_INPUT_PORTS = {1: {"correct_signal": "b", "wrong_signal": "a"}}
    config.SWITCH_INPUT_PORTS = {2: {}}
    config.DUAL_SWITCH_INPUT_PORTS = {3: {}}
    config.CANDLE_PORTS = {4: {}}
    config.TOF_PORTS = {5: {}}
    config.CROSS_DROP_PORTS = {8: {}}
    config.BOOKSHELF_MATRIX = None
    board = BoardInputs(config, PORT_PINS)
    board.apply_defaults()
    return board


def send(inputs, kind, target, payload):
    apply_command(inputs, kind, target, json.dumps(payload))


def test_default_view_lists_every_input(inputs):
    assert inputs.view() == {
        "rfid": {"1": "no_card"},
        "switch": {"2": False, "3a": False, "3b": False, "8": False},
        "candle": {"4": False},
        "tof": {"5": 1000},
    }


@pytest.mark.parametrize(
    "kind, target, payload, group, key, shown",
    [
        ("rfid", "1", {"state": "correct"}, "rfid", "1", "correct"),
        ("switch", "2", {"active": True}, "switch", "2", True),
        ("switch", "3", {"active": True, "signal": "b"}, "switch", "3b", True),
        ("switch", "8", {"active": True}, "switch", "8", True),
        ("candle", "4", {"sensor_active": True}, "candle", "4", True),
        ("tof", "5", {"distance_mm": 245}, "tof", "5", 245),
        ("tof", "5", {"out_of_range": True}, "tof", "5", "out_of_range"),
        ("port", "7", {"a": 1}, "port", "7", {"a": 1}),
    ],
)
def test_each_command(inputs, kind, target, payload, group, key, shown):
    send(inputs, kind, target, payload)
    assert inputs.view()[group][key] == shown


def test_tof_command_reaches_the_sensor(inputs):
    send(inputs, "tof", "5", {"distance_mm": 245})
    assert machine.sim_tof(10).distance_mm == 245


def test_book_command():
    config = types.SimpleNamespace(**{name: {} for name, _ in PORT_TYPES})
    config.BOOKSHELF_MATRIX = {"prop": "bookshelf"}
    board = BoardInputs(config, PORT_PINS)
    send(board, "book", "4", {"state": "out"})
    assert board.view()["books"]["4"] == "out"
    assert board.view()["books"]["5"] == "in"


def test_raw_levels_replace_the_meaning_until_a_normal_command(inputs):
    send(inputs, "port", "1", {"a": 1, "b": 1})
    assert Pin(2, Pin.IN).value() == 1
    assert "rfid" not in inputs.view()
    assert inputs.view()["port"] == {"1": {"a": 1, "b": 1}}
    send(inputs, "rfid", "1", {"state": "wrong"})
    assert inputs.view()["rfid"] == {"1": "wrong"}
    assert "port" not in inputs.view()


def test_raw_levels_on_one_side_of_a_dual_switch(inputs):
    send(inputs, "port", "3", {"a": 0, "b": 0})
    send(inputs, "switch", "3", {"active": True, "signal": "a"})
    view = inputs.view()
    assert view["switch"]["3a"] is True
    assert "3b" not in view["switch"]
    assert view["port"] == {"3": {"b": 0}}


@pytest.mark.parametrize(
    "kind, target, text",
    [
        ("rfid", "1", "not json"),
        ("rfid", "1", ""),
        ("rfid", "1", "[1]"),
        ("rfid", "1", "{}"),
        ("rfid", "1", '{"state": "maybe"}'),
        ("rfid", "1", '{"state": 1}'),
        ("rfid", "1", '{"state": "correct", "extra": 1}'),
        ("rfid", "2", '{"state": "correct"}'),  # a switch port
        ("rfid", "9", '{"state": "correct"}'),
        ("rfid", "x", '{"state": "correct"}'),
        ("rfid", "-1", '{"state": "correct"}'),
        ("switch", "2", '{"active": 1}'),
        ("switch", "2", '{"active": "true"}'),
        ("switch", "3", '{"active": true}'),  # dual switch needs a signal
        ("switch", "2", '{"active": true, "signal": "b"}'),
        ("candle", "4", '{"sensor_active": null}'),
        ("tof", "5", "{}"),
        ("tof", "5", '{"distance_mm": -1}'),
        ("tof", "5", '{"distance_mm": 70000}'),
        ("tof", "5", '{"distance_mm": 2.5}'),
        ("tof", "5", '{"out_of_range": false}'),
        ("tof", "5", '{"distance_mm": 5, "out_of_range": true}'),
        ("tof", "1", '{"distance_mm": 5}'),
        ("book", "1", '{"state": "out"}'),  # no bookshelf here
        ("port", "7", "{}"),
        ("port", "7", '{"a": 2}'),
        ("port", "7", '{"a": true}'),
        ("port", "7", '{"a": 1, "b": 5}'),
        ("dial", "1", "{}"),
    ],
)
def test_bad_commands_change_nothing(inputs, kind, target, text):
    view = inputs.view()
    levels = [Pin(pin, Pin.IN).value() for pair in PORT_PINS for pin in pair]
    with pytest.raises(ValueError):
        apply_command(inputs, kind, target, text)
    assert inputs.view() == view
    assert [Pin(pin, Pin.IN).value() for pair in PORT_PINS for pin in pair] == levels
    assert machine.sim_tof(10).distance_mm == 1000


def test_serve_replies_to_each_command(inputs):
    def line(kind, target, payload):
        return json.dumps(
            {"kind": kind, "target": target, "payload": payload, "topic": "t/" + kind}
        )

    commands = io.StringIO(
        line("rfid", "1", '{"state": "correct"}') + "\n"
        + line("rfid", "1", "junk") + "\n"
        + line("switch", "2", '{"active": true}') + "\n"
    )
    replies = io.StringIO()
    serve(inputs, commands, replies)
    first, second, third, fourth = map(json.loads, replies.getvalue().splitlines())
    assert first["view"]["rfid"]["1"] == "no_card"  # sent before any command
    assert second["view"]["rfid"]["1"] == "correct"
    assert second["view"]["switch"]["2"] is False
    assert third == {"error": "payload is not valid JSON", "topic": "t/rfid"}
    assert fourth["view"]["switch"]["2"] is True


def test_serve_reports_outputs_then_each_change(inputs):
    class Outputs:
        def view(self):
            return {"relay": {"value": True}}

    class Enough(Exception):
        pass

    class Changes:
        waiting = [{"n": 1}, {"n": 2}]

        def get(self):
            if not self.waiting:
                raise Enough
            return self.waiting.pop(0)

        def get_nowait(self):
            if not self.waiting:
                raise queue.Empty
            return self.waiting.pop(0)

    sent = []
    with pytest.raises(Enough):
        sim_commands._run_outputs(Outputs(), Changes(), sent.append)
    view = {"relay": {"value": True}}
    assert sent == [
        {"fired": [], "outputs": view},
        {"fired": [{"n": 1}, {"n": 2}], "outputs": view},
    ]


@pytest.fixture
def knob_inputs():
    config = types.SimpleNamespace(**{name: {} for name, _ in PORT_TYPES})
    config.DOORKNOB_PUZZLE = {"clockwise_sign": 1}
    return BoardInputs(config, PORT_PINS)


def test_dial_command_starts_a_turn(knob_inputs):
    assert knob_inputs.view()["dial"] == 0
    send(knob_inputs, "dial", "", {"angle_degrees": 10, "rate_dps": 1000})
    assert knob_inputs.view()["dial"] == 0  # not there instantly
    knob_inputs.dial.advance(0.05)
    assert knob_inputs.view()["dial"] == 10


def test_dial_command_with_direction(knob_inputs):
    send(knob_inputs, "dial", "", {"angle_degrees": 10.5, "direction": "ccw"})
    knob_inputs.dial.advance(0.05)
    assert knob_inputs.view()["dial"] == 354  # 120 degrees a second, backwards


@pytest.mark.parametrize(
    "target, text",
    [
        ("", "{}"),
        ("", '{"angle_degrees": "90"}'),
        ("", '{"angle_degrees": true}'),
        ("", '{"angle_degrees": 360}'),
        ("", '{"angle_degrees": -1}'),
        ("", '{"angle_degrees": NaN}'),
        ("", '{"angle_degrees": 90, "rate_dps": 0}'),
        ("", '{"angle_degrees": 90, "rate_dps": 1001}'),
        ("", '{"angle_degrees": 90, "rate_dps": Infinity}'),
        ("", '{"angle_degrees": 90, "rate_dps": null}'),
        ("", '{"angle_degrees": 90, "direction": "left"}'),
        ("", '{"angle_degrees": 90, "speed": 5}'),
        ("1", '{"angle_degrees": 90}'),
    ],
)
def test_bad_dial_commands_do_not_move_it(knob_inputs, target, text):
    with pytest.raises(ValueError):
        apply_command(knob_inputs, "dial", target, text)
    assert knob_inputs.dial.advance(0.05) is False
    assert knob_inputs.view()["dial"] == 0


def test_a_board_without_a_dial_rejects_it(inputs):
    with pytest.raises(ValueError, match="no dial"):
        send(inputs, "dial", "", {"angle_degrees": 90})
    assert "dial" not in inputs.view()
