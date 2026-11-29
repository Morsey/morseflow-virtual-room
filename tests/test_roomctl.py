"""The ./room command, tested with small stand-in programs."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from roomctl import __main__ as cli
from roomctl import parts
from roomctl.parts import Failed, Part, Room

REPO = Path(__file__).resolve().parent.parent
FOREVER = "import time; time.sleep(60)"
CRASH = "print('it broke'); raise SystemExit(1)"
STUBBORN = ("import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "print('ready'); time.sleep(60)")
SERVE = ("import socket, time; s = socket.socket(); "
         "s.bind(('127.0.0.1', {})); s.listen(8); time.sleep(60)")


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(parts, "SETTLE_S", 0.3)
    monkeypatch.setattr(parts, "STOP_TIMEOUT_S", 1)


@pytest.fixture
def make(tmp_path):
    """Build a Room from stand-ins; kills whatever a test leaves running."""
    rooms = []

    def build(*chosen):
        room = Room(chosen, tmp_path / "run", sys.executable, tmp_path)
        rooms.append(room)
        return room

    yield build
    for room in rooms:
        for name in room.parts:
            room.stop(name)


def part(name, code, **options):
    return Part(name, name.title(), ["-c", code], **options)


def gone(pid):
    try:
        done, _ = os.waitpid(pid, os.WNOHANG)  # the test is its parent
    except ChildProcessError:
        return True
    return done == pid


def test_start_status_and_stop(make):
    room = make(part("a", FOREVER))
    assert room.running("a") is None
    pid = room.start("a")
    assert room.running("a") == pid
    assert os.getsid(pid) == pid  # survives the terminal closing
    assert room.stop("a") is True
    assert room.running("a") is None and gone(pid)
    assert room.stop("a") is False


def test_waits_for_the_web_page(make):
    port = free_port()
    room = make(part("web", SERVE.format(port), port=port))
    room.start("web")
    assert parts.listening(port)


def test_a_part_that_dies_at_once_is_reported_with_its_log(make):
    room = make(part("a", CRASH))
    with pytest.raises(Failed, match="it broke"):
        room.start("a")
    assert room.running("a") is None
    assert "it broke" in room.log_path("a").read_text()


def test_a_page_that_never_appears_is_given_up_on(make, monkeypatch):
    monkeypatch.setattr(parts, "READY_TIMEOUT_S", 0.5)
    room = make(part("web", FOREVER, port=free_port()))
    with pytest.raises(Failed, match="did not become ready"):
        room.start("web")
    assert room.running("web") is None


def test_a_busy_port_is_left_alone(make):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        room = make(part("web", FOREVER, port=port))
        with pytest.raises(Failed, match="already in use"):
            room.start("web")
        assert parts.listening(port)


def test_a_part_ignoring_the_request_is_killed(make):
    room = make(part("a", STUBBORN))
    pid = room.start("a")
    assert room.stop("a") is True
    time.sleep(0.2)
    assert gone(pid)


@pytest.mark.parametrize("field, value", [("started", "Mon Jan  1 00:00:00 2001"),
                                          ("command", "something else")])
def test_a_reused_process_id_is_never_stopped(make, field, value):
    room = make(part("a", FOREVER))
    room.run_dir.mkdir(parents=True)
    bystander = subprocess.Popen([sys.executable, "-c", FOREVER])
    try:
        started, command = parts.processes()[bystander.pid]
        record = {"pid": bystander.pid, "started": started, "command": command,
                  field: value}
        (room.run_dir / "a.json").write_text(json.dumps(record))
        assert room.running("a") is None
        assert room.stop("a") is False
        assert bystander.poll() is None
    finally:
        bystander.kill()
        bystander.wait()


@pytest.mark.parametrize("text", ["junk", "[]", "{}", '{"pid": 1}'])
def test_a_damaged_record_means_stopped(make, text):
    room = make(part("a", FOREVER))
    room.run_dir.mkdir(parents=True)
    (room.run_dir / "a.json").write_text(text)
    assert room.running("a") is None


def test_a_copy_started_by_hand_is_noticed_and_left_alone(make):
    marker = "roomctl-test-marker-{}".format(os.getpid())
    by_hand = subprocess.Popen([sys.executable, "-c", FOREVER, "-m", marker])
    try:
        room = make(part("a", FOREVER, signature=("-m", marker)))
        assert room.started_elsewhere("a") == [by_hand.pid]
        with pytest.raises(Failed, match="started some other way"):
            room.start("a")
        assert room.stop("a") is False
        assert by_hand.poll() is None
    finally:
        by_hand.kill()
        by_hand.wait()


# ---- the command line


@pytest.fixture
def stand_ins(make, monkeypatch):
    port = free_port()
    monkeypatch.setattr(cli, "BROKER_PORT", port)
    broker = socket.socket()
    broker.bind(("127.0.0.1", port))
    broker.listen(64)
    room = make(part("boards", FOREVER, needs_broker=True),
                part("monitor", FOREVER))
    yield room, broker
    broker.close()


def test_commands(stand_ins, capsys):
    room, _ = stand_ins
    assert cli.main(["start"], room) == 0
    assert capsys.readouterr().out.count("started") == 2
    assert cli.main(["start"], room) == 0
    assert capsys.readouterr().out.count("already running") == 2
    assert cli.main(["status"], room) == 0
    out = capsys.readouterr().out
    assert "log: run/boards.log" in out and "Mosquitto       running" in out
    assert cli.main(["stop"], room) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("Monitor") and lines[1].startswith("Boards")


def test_one_part_only(stand_ins):
    room, _ = stand_ins
    cli.main(["start", "monitor"], room)
    assert room.running("monitor") and not room.running("boards")


def test_missing_broker(stand_ins, capsys):
    room, broker = stand_ins
    broker.close()
    assert cli.main(["start"], room) == 1
    assert "brew services start mosquitto" in capsys.readouterr().out
    assert not room.running("boards") and not room.running("monitor")
    # The monitor can still be used for the real room.
    assert cli.main(["start", "monitor"], room) == 0


def test_one_failure_still_starts_the_rest(make, monkeypatch, capsys):
    room = make(part("boards", CRASH), part("monitor", FOREVER))
    assert cli.main(["start"], room) == 1
    assert "NOT STARTED" in capsys.readouterr().out
    assert room.running("monitor")


@pytest.mark.parametrize("argv", [[], ["restart"], ["start", "database"]])
def test_bad_arguments(argv):
    with pytest.raises(SystemExit):
        cli.parse_args(argv)


def test_the_real_parts():
    assert [p.name for p in cli.PARTS] == ["boards", "monitor", "panel"]
    assert [p.port for p in cli.PARTS] == [None, 8766, 8765]
    # No option can point anything at another broker.
    assert all(len(p.args) == 2 for p in cli.PARTS)


def test_the_room_script_runs():
    result = subprocess.run([str(REPO / "room"), "--help"], capture_output=True,
                            text=True, timeout=20)
    assert result.returncode == 0 and "start" in result.stdout
