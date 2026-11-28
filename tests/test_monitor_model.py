import json

import pytest

from monitor.model import Model

ROOT = "morseflow/prodigy/cmcm"


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def model(clock):
    result = Model("prodigy", "cmcm", ["mb-001"], clock=clock, wall=lambda: 5.0)
    result.set_connected(True)
    return result


def send(model, suffix, data, retained=False):
    payload = data if isinstance(data, bytes) else json.dumps(data).encode()
    model.on_message("{}/{}".format(ROOT, suffix), payload, retained)


def online(model, retained=False, board="mb-001"):
    send(model, board + "/status", {"status": "online", "uptime_ms": 1}, retained)


def test_listed_board_not_heard_from(model, clock):
    clock.now += 500
    assert model.health("mb-001") == "never heard from"
    assert model.snapshot()["boards"]["mb-001"]["expected"] is True


@pytest.mark.parametrize(
    "age, health",
    [(0, "online"), (45, "online"), (46, "stale"), (75, "stale"), (76, "offline")],
)
def test_health_follows_the_heartbeat_age(model, clock, age, health):
    online(model)
    clock.now += age
    assert model.health("mb-001") == health


@pytest.mark.parametrize(
    "age, health",
    [(0, "waiting for heartbeat"), (45, "waiting for heartbeat"),
     (46, "stale"), (76, "offline")],
)
def test_a_saved_online_status_is_not_trusted(model, clock, age, health):
    online(model, retained=True)
    clock.now += age
    assert model.health("mb-001") == health


def test_last_will_means_offline_until_it_returns(model):
    online(model)
    send(model, "mb-001/status", {"status": "offline"})
    assert model.health("mb-001") == "offline"
    online(model)
    assert model.health("mb-001") == "online"


def test_a_saved_offline_status_is_offline(model):
    send(model, "mb-001/status", {"status": "offline"}, retained=True)
    assert model.health("mb-001") == "offline"


def test_reconnecting_forgets_old_heartbeats(model, clock):
    online(model)
    clock.now += 100
    model.set_connected(False)
    model.set_connected(True)
    assert model.health("mb-001") == "waiting for heartbeat"


def test_state_alone_is_not_a_heartbeat(model, clock):
    send(model, "mb-001/state", {"state": {"relay_enabled": True}})
    assert model.health("mb-001") == "waiting for heartbeat"
    assert model.snapshot()["boards"]["mb-001"]["state"] == {"relay_enabled": True}


def test_unlisted_boards_appear_when_heard(model):
    online(model, board="mb-005")
    boards = model.snapshot()["boards"]
    assert list(boards) == ["mb-001", "mb-005"]
    assert boards["mb-005"]["expected"] is False


def test_events_are_logged_newest_first(model):
    for n in range(3):
        send(model, "mb-001/event", {"event": "rfid", "data": {"port": n}})
    events = model.snapshot()["events"]
    assert [e["data"]["port"] for e in events] == [2, 1, 0]
    assert events[0] == {"time": 5.0, "board": "mb-001", "event": "rfid",
                         "data": {"port": 2}}


def test_log_keeps_the_last_thousand(model):
    for n in range(1005):
        send(model, "mb-001/event", {"event": "rfid", "data": {"n": n}})
    assert len(model.events) == 1000
    assert model.events[0]["data"]["n"] == 5
    assert len(model.snapshot()["events"]) == 100


def test_latch_pulses_and_commands_are_shown_with_their_age(model, clock):
    send(model, "mb-001/cmd/latch_lock/4", {"open": True})
    send(model, "mb-001/event",
         {"event": "latch_lock", "data": {"lock": 4, "actual_pulse_ms": 25.1}})
    clock.now += 2
    activity = model.snapshot()["boards"]["mb-001"]["activity"]
    assert [a["text"] for a in activity] == [
        "lock 4 pulsed 25.1 ms", 'cmd/latch_lock/4 {"open": true}'
    ]
    assert activity[0]["age"] == 2


def test_bad_commands_are_shown_as_such(model):
    send(model, "mb-001/cmd/port/1", b"junk")
    text = model.snapshot()["boards"]["mb-001"]["activity"][0]["text"]
    assert text == "cmd/port/1 not valid JSON"


@pytest.mark.parametrize(
    "suffix, retained", [("mb-001/cmd/relay", False), ("mb-001/cmd/port/1", True),
                         ("mb-099/cmd/port/1", False)]
)
def test_commands_not_worth_showing(model, suffix, retained):
    send(model, suffix, {}, retained)
    assert model.snapshot()["boards"]["mb-001"]["activity"] == []
    assert "mb-099" not in model.boards
    assert model.health("mb-001") == "never heard from"


def test_audio_indicator(model):
    def audio(commands):
        send(model, "mb-001/event", {"event": "audio", "data": {"commands": commands}})
        return model.snapshot()["boards"]["mb-001"]["audio"]

    assert audio({"volume": 20, "play_track": 3}) == {"track": 3, "volume": 20}
    assert audio({"volume": 10}) == {"track": 3, "volume": 10}
    assert audio({"play_track": 4}) == {"track": 4, "volume": 10}
    assert audio({"stop": True}) == {"track": None, "volume": 10}


@pytest.mark.parametrize(
    "suffix, data",
    [
        ("mb-001/status", b"junk"), ("mb-001/status", b""), ("mb-001/status", [1]),
        ("mb-001/status", {"status": "sideways"}), ("mb-001/status", {}),
        ("mb-001/state", {"state": 5}), ("mb-001/event", {"event": "rfid"}),
        ("mb-001/status/extra", {"status": "online"}),
        ("mb-001/other", {}), ("mb-001/state", b"\xff\xfe"),
    ],
)
def test_unexpected_messages_are_ignored(model, suffix, data):
    send(model, suffix, data)
    assert model.health("mb-001") == "never heard from"
    assert model.ignored == 1


@pytest.mark.parametrize(
    "topic",
    ["morseflow-sim/prodigy/cmcm/mb-001/status", "morseflow/prodigy/other/mb-001/status",
     "morseflow/prodigy/cmcm", "x"],
)
def test_other_topics_do_nothing(model, topic):
    model.on_message(topic, b'{"status": "online"}', False)
    assert model.health("mb-001") == "never heard from"
    assert list(model.boards) == ["mb-001"]


def test_reset_forgets_the_room(model):
    online(model)
    online(model, board="mb-005")
    send(model, "mb-001/event", {"event": "rfid", "data": {}})
    send(model, "mb-001/status", b"junk")
    model.reset()
    data = model.snapshot()
    assert list(data["boards"]) == ["mb-001"]
    assert data["boards"]["mb-001"]["health"] == "never heard from"
    assert (data["events"], data["ignored"], data["connected"]) == ([], 0, False)
