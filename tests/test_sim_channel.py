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
from virtualroom.launcher.supervisor import supervise

ROOT = "morseflow-sim/prodigy/cmcm"


class FakeClient:
    """Records what would be sent to the broker."""

    def __init__(self):
        self.published, self.subscribed, self.connected_to = [], [], None
        self.connected = True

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
    result.links["mb-001"].send = lambda command: sent.append(command) or True
    result.sent = sent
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


def test_subscribes_to_input_topics_only(channel):
    channel._on_connect(channel.client, None, None, 0, None)
    assert channel.client.subscribed == [(ROOT + "/+/in/#", 1)]


def test_command_is_passed_to_the_board(channel):
    channel.handle(ROOT + "/mb-001/in/rfid/3", b'{"state": "correct"}', False)
    assert channel.sent == [{
        "kind": "rfid", "target": "3", "payload": '{"state": "correct"}',
        "topic": ROOT + "/mb-001/in/rfid/3",
    }]
    assert log_entries(channel) == []


def test_dial_command_has_no_number(channel):
    channel.handle(ROOT + "/mb-001/in/dial", b'{"angle_degrees": 90}', False)
    assert (channel.sent[0]["kind"], channel.sent[0]["target"]) == ("dial", "")


@pytest.mark.parametrize(
    "topic, retained, reason",
    [
        (ROOT + "/mb-001/in/rfid/3", True, "retained"),
        (ROOT + "/mb-099/in/rfid/3", False, "no board mb-099"),
        ("morseflow-sim/prodigy/other/mb-001/in/rfid/3", False, "no board mb-001"),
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


def test_command_for_a_stopped_board_is_logged(channel):
    channel.links["mb-001"].send = lambda command: False
    channel.handle(ROOT + "/mb-001/in/rfid/3", b"{}", False)
    assert "has stopped" in log_entries(channel)[0]["reason"]


def test_view_is_published_retained(channel):
    channel.on_reply("mb-001", {"view": {"rfid": {"3": "correct"}}})
    ((topic, payload, qos, retain),) = channel.client.published
    assert (topic, qos, retain) == (ROOT + "/mb-001/view/inputs", 1, True)
    assert json.loads(payload) == {"rfid": {"3": "correct"}}


def test_board_rejection_is_logged(channel):
    channel.on_reply("mb-001", {"error": "no port 9", "topic": "t"})
    assert log_entries(channel) == [{"rejected": "t", "reason": "no port 9"}]


def test_views_are_republished_on_reconnect(channel):
    channel.on_reply("mb-001", {"view": {}})
    channel.client.published.clear()
    channel._on_connect(channel.client, None, None, 0, None)
    assert [t for t, *_ in channel.client.published] == [ROOT + "/mb-001/view/inputs"]


def test_stopping_clears_views_and_ignores_late_replies(channel):
    channel.on_reply("mb-001", {"view": {}})
    channel.client.published.clear()
    channel.stop()
    channel.on_reply("mb-001", {"view": {}})
    assert channel.client.published == [(ROOT + "/mb-001/view/inputs", b"", 1, True)]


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
    supervise([("one", [sys.executable, "-c", ECHO], tmp_path)], os.environ, {"one": link})
    end = time.monotonic() + 2
    while not replies and time.monotonic() < end:
        time.sleep(0.02)
    assert replies == [{"got": {"n": 1}}]
    assert link.send({"n": 2}) is False  # the board has gone
    link.close()
