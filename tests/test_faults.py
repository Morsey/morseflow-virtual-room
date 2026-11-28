import io
import json
import socket
import time
import types

import pytest

import machine
import socket_shim
from machine import I2C, Pin
from virtualroom.launcher.inputs import PORT_TYPES, BoardInputs
from virtualroom.launcher.sim_commands import apply_command, serve

PORT_PINS = ((2, 3), (4, 5), (6, 7), (8, 9), (10, 11), (12, 26), (13, 27), (14, 28))


@pytest.fixture(autouse=True)
def network_up():
    socket_shim.sim_restore_network()
    yield
    socket_shim.sim_restore_network()


def make(**settings):
    config = types.SimpleNamespace(**{name: {} for name, _ in PORT_TYPES})
    config.__dict__.update(settings)
    return BoardInputs(config, PORT_PINS)


@pytest.fixture
def board():
    """Port 1 switch (active 1), port 2 ToF, port 3 output, and no dial."""
    result = make(SWITCH_INPUT_PORTS={1: {"active_value": 1}}, TOF_PORTS={2: {}})
    result.apply_defaults()
    yield result
    result.faults.set_network(False)


def send(board, kind, target, payload):
    apply_command(board, kind, target, json.dumps(payload))


def test_no_faults_at_start(board):
    assert "faults" not in board.view()


def test_missing_tof_sensor(board):
    send(board, "fault/tof", "2", {"enabled": True})
    assert I2C(0, sda=Pin(4), scl=Pin(5)).scan() == []
    assert board.view()["faults"] == {"tof/2": True}
    send(board, "fault/tof", "2", {"enabled": False})
    assert I2C(0, sda=Pin(4), scl=Pin(5)).scan() == [0x29]
    assert "faults" not in board.view()


def test_dial_sensor_error():
    knob = make(DOORKNOB_PUZZLE={"prop": "door_knob"})
    bus = I2C(1, sda=Pin(10), scl=Pin(11))
    send(knob, "fault/dial", "", {"enabled": True})
    with pytest.raises(OSError):
        bus.readfrom_mem(0x36, 0x0C, 2)
    assert knob.view()["faults"] == {"dial": True}
    send(knob, "fault/dial", "", {"enabled": False})
    assert bus.readfrom_mem(0x36, 0x0C, 2) == b"\x00\x00"


def test_stuck_pin_ignores_inputs_until_released(board):
    pin = Pin(2, Pin.IN)
    send(board, "fault/stuck", "1", {"a": 1})
    send(board, "switch", "1", {"active": False})
    assert pin.value() == 1
    assert board.view()["faults"] == {"stuck/1": {"a": 1}}
    send(board, "fault/stuck", "1", {"a": None})
    assert pin.value() == 0  # back to what the switch is set to
    assert "faults" not in board.view()


def test_each_signal_is_held_and_released_separately(board):
    send(board, "fault/stuck", "3", {"a": 1, "b": 0})
    send(board, "fault/stuck", "3", {"a": None})
    assert board.view()["faults"] == {"stuck/3": {"b": 0}}


def test_stuck_does_not_override_an_output():
    pin = Pin(6, Pin.OUT, value=0)
    pin.sim_hold(1)
    assert pin.value() == 0


def connected_pair():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    client = socket_shim.socket()
    client.connect(listener.getsockname())
    peer, _ = listener.accept()
    peer.settimeout(2)
    return listener, client, peer


def test_network_cut_drops_the_connection_and_blocks_new_ones(board):
    listener, client, peer = connected_pair()
    with listener, peer:
        send(board, "fault/network", "", {"enabled": True, "duration_ms": 60000})
        assert peer.recv(1) == b""  # the broker sees it go at once
        assert client.read(1) == b""
        with pytest.raises(OSError):
            client.write(b"x")
        with pytest.raises(OSError, match="simulated network fault"):
            socket_shim.socket().connect(listener.getsockname())
        assert board.view()["faults"] == {"network": True}

        send(board, "fault/network", "", {"enabled": False})
        again = socket_shim.socket()
        again.connect(listener.getsockname())
        again.close()
        client.close()
    assert "faults" not in board.view()


def test_network_comes_back_by_itself_and_says_so(board):
    changed = []
    board.faults.on_change = lambda: changed.append(board.view())
    send(board, "fault/network", "", {"enabled": True, "duration_ms": 100})
    end = time.monotonic() + 2
    while not changed and time.monotonic() < end:
        time.sleep(0.01)
    assert "faults" not in changed[0]
    listener, client, peer = connected_pair()
    for item in (listener, client, peer):
        item.close()


def test_network_cut_lasts_ten_seconds_by_default(board):
    send(board, "fault/network", "", {"enabled": True})
    assert 9 < socket_shim._cut_until - time.monotonic() <= 10


@pytest.mark.parametrize(
    "kind, target, text",
    [
        ("fault/tof", "1", '{"enabled": true}'),  # not a ToF port
        ("fault/tof", "2", "{}"),
        ("fault/tof", "2", '{"enabled": 1}'),
        ("fault/dial", "", '{"enabled": true}'),  # no dial
        ("fault/dial", "1", '{"enabled": true}'),
        ("fault/stuck", "1", "{}"),
        ("fault/stuck", "1", '{"a": 2}'),
        ("fault/stuck", "1", '{"a": true}'),
        ("fault/stuck", "1", '{"c": 1}'),
        ("fault/stuck", "9", '{"a": 1}'),
        ("fault/stuck", "1", '{"a": 1, "b": "x"}'),
        ("fault/network", "", "{}"),
        ("fault/network", "", '{"enabled": true, "duration_ms": 0}'),
        ("fault/network", "", '{"enabled": true, "duration_ms": 3600001}'),
        ("fault/network", "", '{"enabled": true, "duration_ms": 1.5}'),
        ("fault/offline", "", '{"enabled": true}'),  # the launcher's job
    ],
)
def test_bad_fault_commands_change_nothing(board, kind, target, text):
    with pytest.raises(ValueError):
        apply_command(board, kind, target, text)
    assert "faults" not in board.view()
    assert Pin(2, Pin.IN).value() == 0
    assert socket_shim._cut_until == 0


def test_reserved_ports_cannot_be_stuck():
    shelf = make(BOOKSHELF_MATRIX={"prop": "bookshelf"})
    with pytest.raises(ValueError, match="reserved"):
        send(shelf, "fault/stuck", "1", {"a": 1})


def test_serve_reports_when_a_network_fault_ends(board):
    command = json.dumps({
        "kind": "fault/network", "target": "", "topic": "t",
        "payload": '{"enabled": true, "duration_ms": 100}',
    })
    replies = io.StringIO()
    serve(board, io.StringIO(command + "\n"), replies)
    end = time.monotonic() + 2
    while len(replies.getvalue().splitlines()) < 3 and time.monotonic() < end:
        time.sleep(0.01)
    views = [json.loads(line)["view"] for line in replies.getvalue().splitlines()]
    assert [v.get("faults") for v in views] == [None, {"network": True}, None]
