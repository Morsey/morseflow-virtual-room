"""Runs a whole virtual board against a temporary Mosquitto on this machine."""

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

ROOT = "morseflow/prodigy/cmcm/mb-005"


def wait_until(condition, seconds=10):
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


def test_board_runs_obeys_a_command_and_stops(broker, messages):
    # Compare the firmware folder before and after: it must not change.
    before = sorted(str(p) for p in FIRMWARE.rglob("*"))
    launcher = subprocess.Popen(
        [sys.executable, "-m", "virtualroom.launcher", "mb_005", "--port", str(broker)],
        cwd=REPO, env=dict(os.environ), start_new_session=True,
    )

    def latest(suffix):
        found = [p for t, p in messages() if t == "{}/{}".format(ROOT, suffix)]
        return found[-1] if found else None

    try:
        status = wait_until(lambda: latest("status"))
        assert (status["status"], status["board_id"]) == ("online", "mb-005")
        state = wait_until(lambda: latest("state"))
        assert state["state"]["relay_enabled"] is False

        subprocess.run(
            [PUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1",
             "-t", ROOT + "/cmd/relay", "-m", '{"enabled": true}'],
            check=True,
        )
        wait_until(lambda: latest("state")["state"]["relay_enabled"] is True)

        launcher.send_signal(signal.SIGINT)
        assert launcher.wait(timeout=10) == 0
        # The board's connection closed without a goodbye, so the Last Will shows.
        wait_until(lambda: latest("status")["status"] == "offline")
    finally:
        if launcher.poll() is None:
            os.killpg(launcher.pid, signal.SIGKILL)

    with pytest.raises(ProcessLookupError):
        os.killpg(launcher.pid, 0)  # no board process left behind
    assert sorted(str(p) for p in FIRMWARE.rglob("*")) == before
