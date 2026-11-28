import pytest

from virtualroom.launcher.control import Control, parse_command
from virtualroom.launcher.supervisor import ControlError


class FakeSupervisor:
    def __init__(self):
        self.calls, self.requests = [], []

    def submit(self, request):
        self.requests.append(request)

    def start(self, board):
        self.calls.append(("start", board))

    def restart(self, board):
        self.calls.append(("restart", board))

    def stop(self, board):
        raise ControlError("mb-001 is not running")


class FakeChannel:
    boards = {"mb-001": ("prodigy", "cmcm")}

    def __init__(self):
        self.rejected = []

    def reject(self, site, room, topic, reason):
        self.rejected.append(reason)


@pytest.fixture
def control():
    return Control(FakeSupervisor(), FakeChannel())


def send(control, text, site="prodigy"):
    control.handle(site, "cmcm", "topic", text)
    assert control.supervisor.calls == []  # waits for the supervisor's thread
    for request in control.supervisor.requests:
        request()


@pytest.mark.parametrize("action", ["start", "restart"])
def test_command_reaches_the_supervisor(control, action):
    send(control, '{{"{}": "mb-001"}}'.format(action))
    assert control.supervisor.calls == [(action, "mb-001")]
    assert control.channel.rejected == []


@pytest.mark.parametrize(
    "text, reason",
    [
        ("junk", "not valid JSON"),
        ("[]", "exactly one command"),
        ("{}", "exactly one command"),
        ('{"start": "mb-001", "stop": "mb-001"}', "exactly one command"),
        ('{"explode": "mb-001"}', "unsupported"),
        ('{"submit": "mb-001"}', "unsupported"),
        ('{"start": 1}', "needs a board ID"),
        ('{"start": "mb-099"}', "no board mb-099"),
        ('{"stop": "mb-001"}', "not running"),
    ],
)
def test_bad_commands_are_rejected(control, text, reason):
    send(control, text)
    assert control.supervisor.calls == []
    assert reason in control.channel.rejected[0]


def test_board_from_another_room_is_rejected(control):
    send(control, '{"start": "mb-001"}', site="elsewhere")
    assert control.supervisor.calls == []
    assert "no board" in control.channel.rejected[0]


@pytest.mark.parametrize("action", ["start", "stop", "restart"])
def test_parse(action):
    assert parse_command('{{"{}": "mb-002"}}'.format(action)) == (action, "mb-002")
