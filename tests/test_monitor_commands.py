import json
import types

import pytest

from monitor.commands import (ALLOWED_TOPIC, Commander, NeedsConfirmation,
                              Refused)
from monitor.model import Model

ROOT = "morseflow/prodigy/cmcm/mb-001"
STATE = {
    "prop_5v_enabled": True,
    "relay_enabled": False,
    "ports": {
        "1": {"mode": "candle"},
        "2": {"mode": "demon_knocker", "knocker": 4},
        "3": {"mode": "latch_locks"},
        "4": {"mode": "numbers", "pixel_count": 24, "numbers_on": []},
        "5": {"mode": "output"},
        "6": {"mode": "rfid_input"},
        "7": {"mode": "off", "pixel_count": 32, "numbers_on": [],
              "step_count": 3, "segments": True},
    },
    "latch_locks": [{"lock": 13, "port": 3}],
    "doorknob": {"solved": False},
}


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


class FakeClient:
    def __init__(self):
        self.sent, self.connected, self.rc = [], True, 0

    def is_connected(self):
        return self.connected

    def publish(self, topic, payload, qos, retain):
        self.sent.append((topic, json.loads(payload), qos, retain))
        return types.SimpleNamespace(rc=self.rc)


def make(profile="virtual", state=STATE):
    clock = Clock()
    model = Model("prodigy", "cmcm", ["mb-001"], clock=clock)
    model.set_connected(True)
    model.on_message(ROOT + "/status", b'{"status": "online"}', False)
    model.on_message(ROOT + "/state", json.dumps({"state": state}).encode(), False)
    client = FakeClient()
    commander = Commander(model, client, profile, "prodigy", "cmcm", clock=clock)
    return commander, client, model, clock


@pytest.fixture
def armed():
    commander, client, model, clock = make()
    commander.arm()
    return types.SimpleNamespace(
        commander=commander, client=client, model=model, clock=clock
    )


STEP = '[{"action": "led", "led": 4, "pixel": [1, 2, 3]}, {"action": "knocker", "knocker": 4}]'
DIAL = '[{"target": 90, "direction": "cw", "min_travel": 45}]'


@pytest.mark.parametrize(
    "action, values, suffix, message",
    [
        ("latch", {"lock": "13"}, "latch_lock/13", {"open": True}),
        ("latch", {"lock": 13, "duration_ms": 50}, "latch_lock/13",
         {"open": True, "duration_ms": 50}),
        ("led", {"knocker": 4, "pixel": [255, 0, 0]}, "demon_led/4",
         {"pixel": [255, 0, 0]}),
        ("led_off", {"knocker": 4}, "demon_led/4", {"off": True}),
        ("knock", {"knocker": 4, "knocks": 3, "knock_ms": 120, "pause_ms": 180},
         "demon_knocker/4", {"knocks": 3, "knock_ms": 120, "pause_ms": 180}),
        ("knocker_off", {"knocker": 4}, "demon_knocker/4", {"off": True}),
        ("sequence", {"steps": STEP}, "sequence", {"steps": json.loads(STEP)}),
        ("sequence_stop", {}, "sequence", {"stop": True}),
        ("candle", {"port": 1, "on": True}, "port/1", {"on": True}),
        ("candle", {"port": 1, "on": True, "duration_ms": 900}, "port/1",
         {"on": True, "duration_ms": 900}),
        ("candle", {"port": 1, "on": False}, "port/1", {"off": True}),
        ("clock", {"port": 4, "show": "on", "numbers": [1, 12], "color": [0, 0, 9]},
         "port/4", {"numbers_on": [1, 12], "color": [0, 0, 9]}),
        ("clock", {"port": 4, "show": "off", "numbers": [1]}, "port/4",
         {"numbers_off": [1]}),
        ("clock_off", {"port": 4}, "port/4", {"all_off": True}),
        ("leds", {"port": 7, "show": "on", "numbers": [1, 3], "color": [9, 0, 0]},
         "port/7", {"numbers_on": [1, 3], "color": [9, 0, 0]}),
        ("leds", {"port": 7, "show": "off", "numbers": [2]}, "port/7",
         {"numbers_off": [2]}),
        ("leds", {"port": 7, "show": "cycle"}, "port/7", {"cycle": "start"}),
        ("leds", {"port": 7, "show": "rainbow", "color": [1, 1, 1]}, "port/7",
         {"rainbow": "start"}),
        ("leds", {"port": 7, "show": "pulse", "color": [0, 0, 9]}, "port/7",
         {"pulse": "start", "color": [0, 0, 9]}),
        ("leds", {"port": 7, "show": "all_off"}, "port/7", {"all_off": True}),
        ("audio", {"volume": 0}, "audio", {"volume": 0}),
        ("audio", {"track": 3, "volume": 20}, "audio", {"volume": 20, "play_track": 3}),
        ("audio", {"stop": True}, "audio", {"stop": True}),
        ("output", {"port": 5, "signal": "a", "value": "high"}, "port/5", {"a": True}),
        ("output", {"port": 5, "signal": "b", "value": "low"}, "port/5", {"b": False}),
        ("output", {"port": 5, "signal": "b", "value": "pulse", "pulse_ms": 200},
         "port/5", {"b": {"pulse_ms": 200}}),
        ("power", {"enabled": True}, "power", {"enabled": True}),
        ("relay", {"enabled": False}, "relay", {"enabled": False}),
        ("dial_reset", {}, "doorknob/reset", {}),
        ("dial_config", {"sequence": DIAL, "save": False}, "doorknob/config",
         {"sequence": json.loads(DIAL), "save": False}),
    ],
)
def test_each_command(armed, action, values, suffix, message):
    armed.commander.send("mb-001", action, values)
    assert armed.client.sent == [(ROOT + "/cmd/" + suffix, message, 0, False)]
    assert ALLOWED_TOPIC.fullmatch("mb-001/cmd/" + suffix)


@pytest.mark.parametrize(
    "action, values, warning",
    [
        ("power", {"enabled": False}, "resets every PIB"),
        ("status", {}, "drop its connection"),
        ("dial_config", {"sequence": DIAL, "save": True}, "after every restart"),
    ],
)
def test_some_commands_need_confirming(armed, action, values, warning):
    with pytest.raises(NeedsConfirmation, match=warning):
        armed.commander.send("mb-001", action, values)
    assert armed.client.sent == []
    armed.commander.send("mb-001", action, values, confirmed=True)
    assert len(armed.client.sent) == 1


@pytest.mark.parametrize(
    "action, values",
    [
        ("explode", {}), (None, {}), ("relay", None), ("relay", {}),
        ("relay", {"enabled": 1}), ("relay", {"enabled": True, "extra": 1}),
        ("latch", {"lock": "99"}), ("latch", {"lock": "13/../x"}), ("latch", {}),
        ("latch", {"lock": 13, "duration_ms": 0}),
        ("latch", {"lock": 13, "duration_ms": True}),
        ("led", {"knocker": 1, "pixel": [0, 0, 0]}),
        ("led", {"knocker": 4, "pixel": [0, 0, 256]}),
        ("led", {"knocker": 4, "pixel": [0, 0]}),
        ("knock", {"knocker": 4, "knocks": 0}),
        ("candle", {"port": 2, "on": True}), ("candle", {"port": 9, "on": True}),
        ("clock", {"port": 4, "show": "on", "numbers": [13]}),
        ("clock", {"port": 4, "show": "on", "numbers": []}),
        ("clock_off", {"port": 5}),
        ("clock_off", {"port": 7}),
        ("leds", {"port": 4, "show": "cycle"}),
        ("leds", {"port": 7, "show": "on", "numbers": [4]}),
        ("leds", {"port": 7, "show": "on", "numbers": []}),
        ("leds", {"port": 7, "show": "strobe"}),
        ("audio", {}), ("audio", {"volume": 31}), ("audio", {"stop": False}),
        ("output", {"port": 6, "signal": "a", "value": "high"}),
        ("output", {"port": 5, "signal": "c", "value": "high"}),
        ("output", {"port": 5, "signal": "a", "value": "pulse"}),
        ("sequence", {"steps": "junk"}), ("sequence", {"steps": "[]"}),
        ("sequence", {"steps": "[1]"}), ("sequence", {"steps": [{"action": "led"}]}),
        ("sequence", {"steps": '[{"action": "dance"}]'}),
        ("sequence", {"steps": '[{"action": "led", "led": 4}]'}),
        ("sequence", {"steps": '[{"action": "knocker", "knocker": 9}]'}),
        ("sequence", {"steps": '[{"action": "knocker", "knocker": 4, "x": 1}]'}),
        ("sequence", {"steps": '[{"action": "knocker", "knocker": 4, "knocks": 99}]'}),
        ("dial_config", {"sequence": '[{"target": 360}]', "save": False}),
        ("dial_config", {"sequence": '[{"target": 1, "direction": "up"}]', "save": False}),
        ("dial_config", {"sequence": DIAL}),
    ],
)
def test_bad_commands_send_nothing(armed, action, values):
    with pytest.raises(Refused):
        armed.commander.send("mb-001", action, values, confirmed=True)
    assert armed.client.sent == []


def test_boards_lacking_a_feature_are_refused():
    commander, client, *_ = make(state={"prop_5v_enabled": None, "ports": {}})
    commander.arm()
    for action, values in [("power", {"enabled": True}), ("sequence_stop", {}),
                           ("dial_reset", {}), ("latch", {"lock": 13})]:
        with pytest.raises(Refused):
            commander.send("mb-001", action, values)
    assert client.sent == []


def test_disarmed_at_startup():
    commander, client, *_ = make()
    assert commander.armed_seconds() is None
    with pytest.raises(Refused, match="not armed"):
        commander.send("mb-001", "relay", {"enabled": True})
    assert client.sent == []


def test_disarms_after_five_minutes_without_a_command(armed):
    def keep_alive():  # the board keeps sending heartbeats
        armed.model.on_message(ROOT + "/status", b'{"status": "online"}', False)

    armed.clock.now += 299
    keep_alive()
    armed.commander.send("mb-001", "relay", {"enabled": True})
    assert armed.commander.armed_seconds() == 300  # started again
    armed.clock.now += 300
    keep_alive()
    assert armed.commander.armed_seconds() is None
    with pytest.raises(Refused, match="not armed"):
        armed.commander.send("mb-001", "relay", {"enabled": True})
    assert len(armed.client.sent) == 1


def test_a_refused_command_does_not_extend_the_time(armed):
    armed.clock.now += 100
    with pytest.raises(Refused):
        armed.commander.send("mb-001", "relay", {})
    assert armed.commander.armed_seconds() == 200


def test_losing_the_broker_disarms_for_good(armed):
    armed.model.set_connected(False)
    assert armed.commander.armed_seconds() is None
    armed.model.set_connected(True)
    assert armed.commander.armed_seconds() is None


def test_cannot_arm_while_disconnected():
    commander, _, model, _ = make()
    model.set_connected(False)
    with pytest.raises(Refused):
        commander.arm()


def test_arming_the_real_room_needs_confirming():
    commander, *_ = make("real")
    with pytest.raises(NeedsConfirmation, match="REAL ROOM"):
        commander.arm()
    assert commander.armed_seconds() is None
    commander.arm(confirmed=True)
    assert commander.armed_seconds() == 300


@pytest.mark.parametrize("age", [46, 80])
def test_only_online_boards_take_commands(armed, age):
    armed.clock.now += age  # no heartbeat since
    with pytest.raises(Refused, match="not online"):
        armed.commander.send("mb-001", "relay", {"enabled": True})
    with pytest.raises(Refused, match="not online"):
        armed.commander.send("mb-099", "relay", {"enabled": True})
    assert armed.client.sent == []


@pytest.mark.parametrize("problem", ["disconnected", "send failed"])
def test_a_command_that_cannot_go_now_is_not_queued(armed, problem):
    if problem == "disconnected":
        armed.client.connected = False
    else:
        armed.client.rc = 4
    with pytest.raises(Refused):
        armed.commander.send("mb-001", "relay", {"enabled": True})
    assert len(armed.client.sent) == (0 if problem == "disconnected" else 1)


@pytest.mark.parametrize(
    "path",
    ["mb-001/status", "mb-001/state", "mb-001/event", "mb-001/cmd/other",
     "mb-001/cmd/port/1/x", "+/cmd/relay", "mb-001/cmd/latch_lock/#",
     "x/../mb-001/cmd/relay"],
)
def test_forbidden_topics(armed, path):
    assert not ALLOWED_TOPIC.fullmatch(path)
    board, _, suffix = path.partition("/cmd/")
    with pytest.raises(Refused, match="not allowed"):
        armed.commander._publish(board, suffix or "x", "{}")
    assert armed.client.sent == []
