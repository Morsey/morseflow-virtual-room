import pytest

from virtualroom.launcher.control import Control, parse_command
from virtualroom.launcher.supervisor import ControlError


class FakeSupervisor:
    def __init__(self):
        self.calls, self.requests, self.specs = [], [], {}

    def set_specs(self, specs):
        self.specs = specs
        self.calls.append(("set_specs", sorted(specs)))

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
        self.rejected, self.logged, self.rooms = [], [], None

    def set_boards(self, rooms):
        self.rooms = rooms

    def announce(self, site, room, message):
        self.logged.append(message)

    def log(self, board, message):
        self.logged.append(message)

    def reject(self, site, room, topic, reason):
        self.rejected.append(reason)


@pytest.fixture
def control():
    def load():
        return {"mb-002": (["x"], None)}, {"mb-002": ("prodigy", "cmcm")}

    return Control(FakeSupervisor(), FakeChannel(), load)


def send(control, text, site="prodigy"):
    control.handle(site, "cmcm", "topic", text)
    assert control.supervisor.calls == []  # waits for the supervisor's thread
    for request in control.supervisor.requests:
        request()


def send_and_run(control, text):
    control.run("prodigy", "cmcm", "topic", text)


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


def test_reload_replaces_the_board_list(control):
    send_and_run(control, '{"reload_configs": true}')
    assert control.channel.rooms == {"mb-002": ("prodigy", "cmcm")}
    assert control.supervisor.calls == [("set_specs", ["mb-002"])]
    assert control.channel.logged == ["reloaded 1 board configs"]


def test_failed_reload_keeps_the_old_list(control):
    def broken():
        raise ValueError("more than one board has the ID mb-001")

    control.load_boards = broken
    send_and_run(control, '{"reload_configs": true}')
    assert control.supervisor.calls == [] and control.channel.rooms is None
    assert "more than one board" in control.channel.rejected[0]


@pytest.mark.parametrize("value", ["false", '"yes"', "1"])
def test_reload_needs_true(control, value):
    send_and_run(control, '{"reload_configs": %s}' % value)
    assert control.supervisor.calls == []
    assert "needs the value true" in control.channel.rejected[0]


def test_clear_state_deletes_only_that_boards_saved_file(control, tmp_path):
    for name in ("mb-001", "mb-006"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "doorknob_config.json").write_text("{}")
    (tmp_path / "mb-001" / "other.txt").write_text("keep")
    control.supervisor.specs = {"mb-001": (["x"], tmp_path / "mb-001")}
    send_and_run(control, '{"clear_state": "mb-001"}')
    assert sorted(p.name for p in (tmp_path / "mb-001").iterdir()) == ["other.txt"]
    assert (tmp_path / "mb-006" / "doorknob_config.json").exists()
    assert control.channel.logged == ["mb-001: cleared saved state"]


def test_clearing_nothing_is_fine(control, tmp_path):
    control.supervisor.specs = {"mb-001": (["x"], tmp_path / "never-run")}
    send_and_run(control, '{"clear_state": "mb-001"}')
    assert control.channel.logged == ["mb-001: no saved state to clear"]


@pytest.mark.parametrize("board", ["mb-099", "../mb-001"])
def test_clear_state_only_for_known_boards(control, board):
    send_and_run(control, '{"clear_state": "%s"}' % board)
    assert "no board" in control.channel.rejected[0]


def test_clear_state_for_a_removed_board_is_rejected(control):
    send_and_run(control, '{"clear_state": "mb-001"}')  # no spec for it
    assert "no config" in control.channel.rejected[0]
