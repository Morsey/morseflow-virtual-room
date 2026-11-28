"""The supervisor, tested with small stand-in processes instead of boards."""

import os
import signal
import sys

import pytest

from virtualroom.launcher import supervisor

FINISH = "print('hello'); print('bye')"
CRASH = "raise SystemExit(3)"
# Writes its process ID to a file, then runs until stopped.
FOREVER = "import os, time; open('pid', 'w').write(str(os.getpid())); time.sleep(60)"
STUBBORN = "import signal; signal.signal(signal.SIGINT, signal.SIG_IGN); " + FOREVER


def boards(tmp_path, **scripts):
    result = []
    for label, script in scripts.items():
        work_dir = tmp_path / label
        work_dir.mkdir()
        result.append((label, [sys.executable, "-u", "-c", script], work_dir))
    return result


@pytest.fixture
def interrupt_after():
    """Raise KeyboardInterrupt in the test after a delay, like Ctrl-C."""
    previous = signal.signal(signal.SIGALRM, signal.default_int_handler)
    yield lambda seconds: signal.setitimer(signal.ITIMER_REAL, seconds)
    signal.setitimer(signal.ITIMER_REAL, 0)
    signal.signal(signal.SIGALRM, previous)


def assert_not_running(tmp_path, label):
    pid = int((tmp_path / label / "pid").read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_output_lines_are_labelled(tmp_path, capsys):
    supervisor.supervise(boards(tmp_path, one=FINISH, two=FINISH), os.environ)
    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line.startswith("one |")] == ["one | hello", "one | bye"]
    assert "two | hello" in lines


def test_a_board_ending_by_itself_is_a_failure(tmp_path, capsys):
    assert supervisor.supervise(boards(tmp_path, one=CRASH), os.environ) == 1
    assert "one stopped unexpectedly (exit code 3)" in capsys.readouterr().out


def test_one_failure_leaves_the_others_running(tmp_path, capsys, interrupt_after):
    interrupt_after(1.0)
    code = supervisor.supervise(boards(tmp_path, bad=CRASH, good=FOREVER), os.environ)
    out = capsys.readouterr().out
    assert code == 1
    assert "bad stopped unexpectedly" in out
    assert "stopping 1 board(s)" in out
    assert "good stopped unexpectedly" not in out
    assert_not_running(tmp_path, "good")


def test_stopping_ends_every_board(tmp_path, interrupt_after):
    interrupt_after(1.0)
    assert supervisor.supervise(boards(tmp_path, a=FOREVER, b=FOREVER), os.environ) == 0
    assert_not_running(tmp_path, "a")
    assert_not_running(tmp_path, "b")


def test_a_board_ignoring_the_request_is_killed(tmp_path, interrupt_after, monkeypatch):
    monkeypatch.setattr(supervisor, "STOP_TIMEOUT_S", 0.3)
    interrupt_after(1.0)
    assert supervisor.supervise(boards(tmp_path, stuck=STUBBORN), os.environ) == 0
    assert_not_running(tmp_path, "stuck")


def test_failure_to_start_one_board_leaves_none_running(tmp_path):
    good = boards(tmp_path, good=FOREVER)
    missing = [("missing", ["/no/such/program"], tmp_path)]
    with pytest.raises(FileNotFoundError):
        supervisor.supervise(good + missing, os.environ)
    # "good" may not have written its ID yet, so check for leftover children.
    with pytest.raises(ChildProcessError):
        os.waitpid(-1, os.WNOHANG)
