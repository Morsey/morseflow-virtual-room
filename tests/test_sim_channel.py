import json
import os
import sys
import time
import types

import pytest

from virtualroom.launcher import sim_channel
from virtualroom.launcher.board_link import BoardLink
from virtualroom.launcher.guard import UnsafeBroker
from virtualroom.launcher.sim_channel import SimChannel
from virtualroom.launcher.supervisor import NoHooks, Supervisor

ROOT = "morseflow-sim/prodigy/cmcm"


class FakeClient:
    """Records what would be sent to the broker."""

    def __init__(self):
        self.published, self.subscribed, self.connected_to = [], [], None
        self.connected = True
        self.will = None

    def will_set(self, topic, payload, qos=0, retain=False):
        self.will = (topic, payload, qos, retain)

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload, qos, retain))
        return types.SimpleNamespace(wait_for_publish=lambda timeout: None)

    def subscribe(self, topic, qos=0):
        self.subscribed.append((topic, qos))

    def connect_async(self, host, port):
        self.connected_to = (host, port)

    def is_connected(self):
        return self.connected

    def loop_start(self):
        pass

    loop_stop = disconnect = loop_start


@pytest.fixture
def channel():
    result = SimChannel({"mb-001": ("prodigy", "cmcm")}, 1883, client=FakeClient())
    sent = []
    link = result.new_link("mb-001")
    link.send = lambda command: sent.append(command) or True
    result.sent = sent
    result.link = link
    return result


def log_entries(channel):
    return [json.loads(p) for t, p, *_ in channel.client.published if t.endswith("/log")]


def test_connects_only_to_the_loopback_address(channel):
    channel.start()
    assert channel.client.connected_to == ("127.0.0.1", 1883)


def test_guard_is_checked_before_connecting(channel, monkeypatch):
    def refuse(host, port):
        raise UnsafeBroker("no")

    monkeypatch.setattr(sim_channel, "check_broker", refuse)
    with pytest.raises(UnsafeBroker):
        channel.start()
    assert channel.client.connected_to is None


def test_subscribes_to_inputs_and_launcher_commands(channel):
    channel._on_connect(channel.client, None, None, 0, None)
    assert channel.client.subscribed == [
        (ROOT + "/+/in/#", 1), (ROOT + "/+/fault/#", 1), (ROOT + "/_launcher/cmd", 1)
    ]


def test_command_is_passed_to_the_board(channel):
    channel.handle(ROOT + "/mb-001/in/rfid/3", b'{"state": "correct"}', False)
    assert channel.sent == [{
        "kind": "rfid", "target": "3", "payload": '{"state": "correct"}',
        "topic": ROOT + "/mb-001/in/rfid/3",
    }]
    assert log_entries(channel) == []


@pytest.mark.parametrize(
    "suffix, kind, target",
    [
        ("network", "fault/network", ""),
        ("dial", "fault/dial", ""),
        ("tof/1", "fault/tof", "1"),
        ("stuck/3", "fault/stuck", "3"),
    ],
)
def test_fault_commands_are_passed_to_the_board(channel, suffix, kind, target):
    channel.handle(ROOT + "/mb-001/fault/" + suffix, b"{}", False)
    assert (channel.sent[0]["kind"], channel.sent[0]["target"]) == (kind, target)


def test_offline_fault_is_handled_by_the_launcher(channel):
    got = []
    channel.on_offline = lambda *command: got.append(command)
    topic = ROOT + "/mb-001/fault/offline"
    channel.handle(topic, b"{}", False)
    assert got == [("prodigy", "cmcm", topic, "mb-001", "{}")]
    assert channel.sent == []
    channel.handle(topic, b"{}", True)
    assert len(got) == 1 and "retained" in log_entries(channel)[0]["reason"]


@pytest.mark.parametrize("suffix", ["in/rfid/3", "fault/dial"])
def test_commands_to_a_powered_off_board_are_rejected(channel, suffix):
    channel.status_changed({"mb-001": {"running": True, "fault": "power"}})
    channel.handle(ROOT + "/mb-001/" + suffix, b"{}", False)
    assert channel.sent == []
    assert "powered off" in log_entries(channel)[0]["reason"]


def test_dial_command_has_no_number(channel):
    channel.handle(ROOT + "/mb-001/in/dial", b'{"angle_degrees": 90}', False)
    assert (channel.sent[0]["kind"], channel.sent[0]["target"]) == ("dial", "")


@pytest.mark.parametrize(
    "topic, retained, reason",
    [
        (ROOT + "/mb-001/in/rfid/3", True, "retained"),
        (ROOT + "/mb-099/in/rfid/3", False, "no board mb-099"),
        ("morseflow-sim/prodigy/other/mb-001/in/rfid/3", False, "no board mb-001"),
        (ROOT + "/_launcher/cmd", True, "retained"),
        (ROOT + "/mb-001/in/dial/3", False, "unsupported"),
        (ROOT + "/mb-001/in/rfid", False, "unsupported"),
        (ROOT + "/mb-001/in/rfid/3/extra", False, "unsupported"),
    ],
)
def test_rejections_are_logged_and_not_forwarded(channel, topic, retained, reason):
    channel.handle(topic, b"{}", retained)
    assert channel.sent == []
    (entry,) = log_entries(channel)
    assert entry["rejected"] == topic and reason in entry["reason"]


@pytest.mark.parametrize(
    "topic",
    ["morseflow/prodigy/cmcm/mb-001/cmd/relay", ROOT + "/mb-001/view/inputs", "x"],
)
def test_other_topics_are_ignored(channel, topic):
    channel.handle(topic, b"{}", False)
    assert channel.sent == [] and channel.client.published == []


@pytest.mark.parametrize("gone", ["pipe broken", "never started"])
def test_command_for_a_stopped_board_is_logged(channel, gone):
    if gone == "pipe broken":
        channel.link.send = lambda command: False
    else:
        channel.board_stopped("mb-001")
    channel.handle(ROOT + "/mb-001/in/rfid/3", b"{}", False)
    assert "not running" in log_entries(channel)[0]["reason"]


def test_launcher_commands_are_passed_on(channel):
    got = []
    channel.on_command = lambda *command: got.append(command)
    channel.handle(ROOT + "/_launcher/cmd", b'{"stop": "mb-001"}', False)
    assert got == [("prodigy", "cmcm", ROOT + "/_launcher/cmd", '{"stop": "mb-001"}')]


def test_view_is_published_retained(channel):
    channel.on_reply("mb-001", channel.link, {"view": {"rfid": {"3": "correct"}}})
    ((topic, payload, qos, retain),) = channel.client.published
    assert (topic, qos, retain) == (ROOT + "/mb-001/view/inputs", 1, True)
    assert json.loads(payload) == {"rfid": {"3": "correct"}}


def test_board_rejection_is_logged(channel):
    channel.on_reply("mb-001", channel.link, {"error": "no port 9", "topic": "t"})
    assert log_entries(channel) == [{"rejected": "t", "reason": "no port 9"}]


def test_stopped_board_loses_its_view_and_late_replies_are_ignored(channel):
    old = channel.link
    channel.on_reply("mb-001", old, {"view": {}})
    channel.client.published.clear()
    channel.board_stopped("mb-001")
    channel.new_link("mb-001")
    channel.on_reply("mb-001", old, {"view": {}})
    assert channel.client.published == [(ROOT + "/mb-001/view/inputs", b"", 1, True)]


def test_status_is_published_retained(channel):
    channel.status_changed({"mb-001": {"running": True}})
    ((topic, payload, qos, retain),) = channel.client.published
    assert (topic, qos, retain) == (ROOT + "/_launcher/status", 1, True)
    assert json.loads(payload) == {"boards": {"mb-001": {"running": True}}}


def test_killed_launcher_leaves_no_status(channel):
    channel.start()
    assert channel.client.will == (ROOT + "/_launcher/status", b"", 1, True)


def test_views_and_status_are_republished_on_reconnect(channel):
    channel.on_reply("mb-001", channel.link, {"view": {}})
    channel.status_changed({"mb-001": {"running": True}})
    channel.client.published.clear()
    channel._on_connect(channel.client, None, None, 0, None)
    assert [t for t, *_ in channel.client.published] == [
        ROOT + "/mb-001/view/inputs", ROOT + "/_launcher/status"
    ]


def test_stopping_clears_retained_messages_and_ignores_late_replies(channel):
    channel.on_reply("mb-001", channel.link, {"view": {}})
    channel.client.published.clear()
    channel.stop()
    channel.on_reply("mb-001", channel.link, {"view": {}})
    channel.status_changed({"mb-001": {"running": False}})
    assert channel.client.published == [
        (ROOT + "/mb-001/view/inputs", b"", 1, True),
        (ROOT + "/_launcher/status", b"", 1, True),
    ]


def test_reloading_adds_and_removes_boards_but_keeps_running_ones(channel):
    channel.set_boards({"mb-002": ("prodigy", "cmcm")})  # mb-001 removed
    assert set(channel.boards) == {"mb-001", "mb-002"}  # mb-001 still running
    channel.board_stopped("mb-001")
    channel.set_boards({"mb-002": ("prodigy", "cmcm")})
    assert set(channel.boards) == {"mb-002"}


def test_a_changed_room_applies_when_the_board_restarts(channel):
    channel.set_boards({"mb-001": ("prodigy", "attic")})
    assert channel.boards["mb-001"] == ("prodigy", "cmcm")
    assert ("morseflow-sim/prodigy/cmcm/_launcher/cmd", 1) in channel.client.subscribed
    channel.board_stopped("mb-001")
    channel.new_link("mb-001")
    assert channel.boards["mb-001"] == ("prodigy", "attic")


def test_fired_outputs_are_published_and_the_view_retained(channel):
    changes = [{"name": "lock 1", "value": True}, {"name": "lock 1", "value": False}]
    outputs = {"lock 1": {"value": False}}
    channel.on_reply("mb-001", channel.link, {"fired": changes, "outputs": outputs})
    sent = [(t, json.loads(p), q, r) for t, p, q, r in channel.client.published]
    assert sent == [
        (ROOT + "/mb-001/view/fired", changes[0], 1, False),
        (ROOT + "/mb-001/view/fired", changes[1], 1, False),
        (ROOT + "/mb-001/view/outputs", outputs, 1, True),
    ]


def test_changes_are_dropped_but_the_view_kept_without_a_broker(channel):
    channel.client.connected = False
    channel.on_reply("mb-001", channel.link, {"fired": [{"n": 1}], "outputs": {}})
    assert [t for t, *_ in channel.client.published] == [ROOT + "/mb-001/view/outputs"]
    channel.client.published.clear()
    channel._on_connect(channel.client, None, None, 0, None)
    assert [t for t, *_ in channel.client.published] == [ROOT + "/mb-001/view/outputs"]


@pytest.mark.parametrize("end", ["board_stopped", "stop"])
def test_the_output_view_is_cleared(channel, end):
    channel.on_reply("mb-001", channel.link, {"fired": [], "outputs": {}})
    channel.client.published.clear()
    if end == "stop":
        channel.stop()
    else:
        channel.board_stopped("mb-001")
    assert (ROOT + "/mb-001/view/outputs", b"", 1, True) in channel.client.published


# A stand-in board: answers one command, then ends.
ECHO = """
import json, os, sys
read_fd, write_fd = int(sys.argv[-2]), int(sys.argv[-1])
command = json.loads(os.fdopen(read_fd).readline())
os.fdopen(write_fd, "w").write(json.dumps({"got": command}) + "\\n")
"""


def test_commands_and_replies_cross_the_pipes(tmp_path):
    replies = []
    link = BoardLink(replies.append)
    link.send({"n": 1})  # sent early, waits in the pipe

    class Hooks(NoHooks):
        def new_link(self, label):
            return link

    boards = Supervisor(
        {"one": ([sys.executable, "-c", ECHO], tmp_path)}, os.environ, Hooks()
    )
    boards.start("one")
    end = time.monotonic() + 2
    while not replies and time.monotonic() < end:
        time.sleep(0.02)
    assert replies == [{"got": {"n": 1}}]
    boards._running["one"].wait(timeout=2)
    assert link.send({"n": 2}) is False  # the board has gone
    link.close()
