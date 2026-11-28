"""The supervisor, tested with small stand-in processes instead of boards."""

import os
import signal
import sys
import threading
import time

import pytest

from virtualroom.launcher import supervisor
from virtualroom.launcher.supervisor import ControlError, Supervisor

FINISH = "print('hello'); print('bye')"
CRASH = "raise SystemExit(3)"
# Writes its process ID to a file, then runs until stopped.
FOREVER = "import os, time; open('pid', 'w').write(str(os.getpid())); time.sleep(60)"
STUBBORN = "import signal; signal.signal(signal.SIGINT, signal.SIG_IGN); " + FOREVER


def specs(tmp_path, **scripts):
    return {
        label: ([sys.executable, "-u", "-c", script], tmp_path / label)
        for label, script in scripts.items()
    }


class Hooks(supervisor.NoHooks):
    def __init__(self):
        self.statuses, self.stopped, self.logged = [], [], []

    def status_changed(self, status):
        self.statuses.append(status)

    def board_stopped(self, label):
        self.stopped.append(label)

    def log(self, label, message):
        self.logged.append(message)


@pytest.fixture
def interrupt_after():
    """Raise KeyboardInterrupt in the test after a delay, like Ctrl-C."""
    previous = signal.signal(signal.SIGALRM, signal.default_int_handler)
    yield lambda seconds: signal.setitimer(signal.ITIMER_REAL, seconds)
    signal.setitimer(signal.ITIMER_REAL, 0)
    signal.signal(signal.SIGALRM, previous)


@pytest.fixture
def make(tmp_path):
    """Build a supervisor; kills anything a test leaves running."""
    made = []

    def build(**scripts):
        result = Supervisor(specs(tmp_path, **scripts), os.environ, Hooks())
        made.append(result)
        return result

    yield build
    for item in made:
        for process in item._running.values():
            process.kill()
            process.wait()


def pid_of(tmp_path, label):
    """The process ID a FOREVER script has written, once it has."""
    path = tmp_path / label / "pid"
    end = time.monotonic() + 5
    while not (path.exists() and path.read_text()):
        assert time.monotonic() < end
        time.sleep(0.01)
    return int(path.read_text())


def assert_not_running(pid):
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def run_all(board_supervisor, interrupt_after, seconds=1.0):
    interrupt_after(seconds)
    return board_supervisor.run(list(board_supervisor.specs))


def test_output_lines_are_labelled(make, interrupt_after, capsys):
    run_all(make(one=FINISH, two=FINISH), interrupt_after)
    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line.startswith("one |")] == ["one | hello", "one | bye"]
    assert "two | hello" in lines


def test_a_board_ending_by_itself_is_a_failure(make, interrupt_after, capsys):
    boards = make(one=CRASH)
    assert run_all(boards, interrupt_after) == 1
    assert "one stopped unexpectedly (exit code 3)" in capsys.readouterr().out
    assert boards.status() == {"one": {"running": False, "exit_code": 3}}
    assert boards.hooks.stopped == ["one"]
    assert "exit code 3" in boards.hooks.logged[0]


def test_one_failure_leaves_the_others_running(make, interrupt_after, capsys, tmp_path):
    assert run_all(make(bad=CRASH, good=FOREVER), interrupt_after) == 1
    out = capsys.readouterr().out
    assert "stopping 1 board(s)" in out
    assert "good stopped unexpectedly" not in out
    assert_not_running(pid_of(tmp_path, "good"))


def test_keeps_running_with_nothing_left(make, interrupt_after):
    began = time.monotonic()
    run_all(make(one=CRASH), interrupt_after, 0.8)
    assert time.monotonic() - began >= 0.7


def test_stopping_ends_every_board(make, interrupt_after, tmp_path):
    assert run_all(make(a=FOREVER, b=FOREVER), interrupt_after) == 0
    assert_not_running(pid_of(tmp_path, "a"))
    assert_not_running(pid_of(tmp_path, "b"))


@pytest.mark.parametrize("how", ["shutdown", "stop"])
def test_a_board_ignoring_the_request_is_killed(
    make, interrupt_after, monkeypatch, tmp_path, how
):
    monkeypatch.setattr(supervisor, "STOP_TIMEOUT_S", 0.3)
    boards = make(stuck=STUBBORN)
    if how == "shutdown":
        run_all(boards, interrupt_after)
    else:
        boards.start("stuck")
        pid_of(tmp_path, "stuck")
        boards.stop("stuck")
    assert_not_running(pid_of(tmp_path, "stuck"))


def test_failure_to_start_one_board_leaves_none_running(make, tmp_path):
    boards = make(good=FOREVER)
    boards.specs["missing"] = (["/no/such/program"], tmp_path / "missing")
    with pytest.raises(ControlError, match="could not start missing"):
        boards.run(["good", "missing"])
    with pytest.raises(ChildProcessError):
        os.waitpid(-1, os.WNOHANG)


def test_start_stop_and_restart(make, tmp_path):
    boards = make(a=FOREVER, b=FOREVER)
    boards.start("a")
    first = pid_of(tmp_path, "a")
    assert boards.status() == {"a": {"running": True}, "b": {"running": False}}

    boards.stop("a")
    assert_not_running(first)
    assert boards.status()["a"] == {"running": False}  # not a failure
    assert boards.any_failed is False

    (tmp_path / "a" / "pid").unlink()
    boards.start("a")
    second = pid_of(tmp_path, "a")
    (tmp_path / "a" / "pid").unlink()
    boards.restart("a")
    assert_not_running(second)
    assert pid_of(tmp_path, "a") not in (first, second)
    assert boards.hooks.statuses[-1] == boards.status()


def test_restarting_a_stopped_board_starts_it(make):
    boards = make(a=FOREVER)
    boards.restart("a")
    assert boards.status()["a"]["running"] is True


@pytest.mark.parametrize(
    "running, action, label, message",
    [
        (True, "start", "a", "already running"),
        (False, "stop", "a", "not running"),
        (False, "start", "z", "no board z"),
        (False, "restart", "z", "no board z"),
        (False, "stop", "z", "not running"),
    ],
)
def test_impossible_requests_are_refused(make, running, action, label, message):
    boards = make(a=FOREVER)
    if running:
        boards.start("a")
    before = boards.status()
    with pytest.raises(ControlError, match=message):
        getattr(boards, action)(label)
    assert boards.status() == before


def test_requests_from_another_thread_are_carried_out(make, interrupt_after):
    boards = make(a=FOREVER)
    seen = []
    threading.Timer(0.2, lambda: boards.submit(lambda: boards.start("a"))).start()
    threading.Timer(0.6, lambda: boards.submit(lambda: seen.append(boards.status()))).start()
    interrupt_after(1.0)
    boards.run([])
    assert seen == [{"a": {"running": True}}]


def test_starting_clears_an_old_failure(make, interrupt_after, tmp_path):
    boards = make(a=CRASH)
    run_all(boards, interrupt_after)
    boards.specs["a"] = specs(tmp_path, a=FOREVER)["a"]
    boards.start("a")
    assert boards.status()["a"] == {"running": True}
