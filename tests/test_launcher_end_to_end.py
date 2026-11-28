"""Runs whole virtual boards against a temporary Mosquitto on this machine."""

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FIRMWARE = REPO.parent / "MorseFlow"


def find(program):
    # Homebrew puts the broker in sbin, which is often not on the PATH.
    return shutil.which(program) or shutil.which(program, path="/opt/homebrew/sbin")


MOSQUITTO, SUB, PUB = find("mosquitto"), find("mosquitto_sub"), find("mosquitto_pub")

pytestmark = pytest.mark.skipif(
    not (MOSQUITTO and SUB and PUB and (FIRMWARE / "firmware").is_dir()),
    reason="needs Mosquitto and the MorseFlow repo beside this one",
)

ALL_BOARDS = sorted(p.stem for p in FIRMWARE.glob("firmware/morseboard/board_configs/mb_*.py"))


def wait_until(condition, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = condition()
        if result:
            return result
        time.sleep(0.05)
    pytest.fail("timed out waiting")


def listening(port):
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


@pytest.fixture
def broker(tmp_path):
    """A private broker, so the test leaves nothing on your own one."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config = tmp_path / "broker.conf"
    config.write_text(
        "listener {} 127.0.0.1\nallow_anonymous true\npersistence false\n".format(port)
    )
    process = subprocess.Popen([MOSQUITTO, "-c", str(config)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_until(lambda: listening(port))
    yield port
    process.kill()
    process.wait()


@pytest.fixture
def messages(broker, tmp_path):
    """A function returning every (topic, payload) the broker has passed on."""
    log = tmp_path / "messages.txt"
    with log.open("w") as output:
        subscriber = subprocess.Popen(
            [SUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1", "-v", "-t", "#"],
            stdout=output,
        )

    def read():
        lines = log.read_text().split("\n")[:-1]  # complete lines only
        return [(t, json.loads(p)) for t, p in (line.split(" ", 1) for line in lines)]

    yield read
    subscriber.kill()
    subscriber.wait()


@pytest.mark.parametrize(
    "arguments, boards",
    [(["mb_005"], ["mb_005"]), ([], ALL_BOARDS)],
    ids=["one board", "all boards"],
)
def test_boards_run_obey_a_command_and_stop(broker, messages, tmp_path, arguments, boards):
    # Compare the firmware folder before and after: it must not change.
    before = sorted(str(p) for p in FIRMWARE.rglob("*"))
    output = tmp_path / "launcher.log"
    with output.open("w") as log:
        launcher = subprocess.Popen(
            [sys.executable, "-m", "virtualroom.launcher", *arguments, "--port", str(broker)],
            cwd=REPO, env=dict(os.environ), start_new_session=True,
            stdout=log, stderr=subprocess.STDOUT,
        )
    ids = [name.replace("_", "-") for name in boards]

    def latest(board_id, suffix):
        topic = "morseflow/prodigy/cmcm/{}/{}".format(board_id, suffix)
        found = [p for t, p in messages() if t == topic]
        return found[-1] if found else None

    def relay_is(board_id, value):
        state = latest(board_id, "state")
        return bool(state) and state["state"]["relay_enabled"] is value

    def at_rest(board_id):
        """Candle sensors idle and, where fitted, every book in."""
        state = latest(board_id, "state")["state"]
        shelf = state.get("bookshelf")
        if shelf and not shelf["ready"]:  # the first scan has not finished
            return False
        assert not any(c["sensor_active"] for c in state["candles"])
        assert not any(s["active"] for s in state["switches"])
        assert not shelf or {b["state"] for b in shelf["books"]} == {"in"}
        return True

    try:
        for board_id in ids:
            status = wait_until(lambda: latest(board_id, "status"))
            assert (status["status"], status["board_id"]) == ("online", board_id)
            wait_until(lambda: relay_is(board_id, False))

        for board_id in ids:
            subprocess.run(
                [PUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1",
                 "-t", "morseflow/prodigy/cmcm/{}/cmd/relay".format(board_id),
                 "-m", '{"enabled": true}'],
                check=True,
            )
        for board_id in ids:
            wait_until(lambda: relay_is(board_id, True))
            wait_until(lambda: at_rest(board_id))

        launcher.send_signal(signal.SIGINT)
        assert launcher.wait(timeout=10) == 0
        # Connections closed without a goodbye, so each Last Will shows.
        for board_id in ids:
            wait_until(lambda: latest(board_id, "status")["status"] == "offline")
    finally:
        if launcher.poll() is None:
            os.killpg(launcher.pid, signal.SIGKILL)

    with pytest.raises(ProcessLookupError):
        os.killpg(launcher.pid, 0)  # no board process left behind
    log_text = output.read_text()
    for board_id in ids:
        assert "{} | [mqtt] connected and subscribed".format(board_id) in log_text
    assert "stopped unexpectedly" not in log_text
    assert sorted(str(p) for p in FIRMWARE.rglob("*")) == before
