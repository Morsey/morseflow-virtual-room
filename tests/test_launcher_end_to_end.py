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
    """A function returning every (topic, payload) seen on the board topics."""
    log = tmp_path / "messages.txt"
    with log.open("w") as output:
        subscriber = subprocess.Popen(
            [SUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1", "-v", "-t", "morseflow/#"],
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


SIM = "morseflow-sim/prodigy/cmcm"


def test_inputs_can_be_changed_over_mqtt(broker, tmp_path):
    """Publish to the sim channel, then see the firmware's own event (spec 9.3)."""
    log = tmp_path / "all.txt"
    with log.open("w") as output:
        subscriber = subprocess.Popen(
            [SUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1", "-v", "-t", "#"],
            stdout=output,
        )
    with (tmp_path / "launcher.log").open("w") as output:
        launcher = subprocess.Popen(
            [sys.executable, "-m", "virtualroom.launcher", "mb_001", "mb_006",
             "mb_010", "--port", str(broker)],
            cwd=REPO, env=dict(os.environ), start_new_session=True,
            stdout=output, stderr=subprocess.STDOUT,
        )

    def received(topic):
        """Every payload seen on a topic. An empty payload becomes None."""
        found = []
        for line in log.read_text().split("\n")[:-1]:
            seen, _, payload = line.partition(" ")
            if seen == topic:
                # mosquitto_sub shows an empty payload as "(null)".
                empty = payload in ("", "(null)")
                found.append(None if empty else json.loads(payload))
        return found

    def view(board):
        found = received("{}/{}/view/inputs".format(SIM, board))
        return found[-1] if found else None

    def publish(topic, payload):
        subprocess.run(
            [PUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1", "-t", topic,
             "-m", payload],
            check=True,
        )

    def event(board, kind, **expected):
        topic = "morseflow/prodigy/cmcm/{}/event".format(board)
        return lambda: any(
            e["event"] == kind and expected.items() <= e["data"].items()
            for e in received(topic)
        )

    try:
        for board in ("mb-001", "mb-006", "mb-010"):
            wait_until(lambda: view(board))
            status = "morseflow/prodigy/cmcm/{}/status".format(board)
            wait_until(lambda: received(status))
        wait_until(lambda: view("mb-006")["books"]["4"] == "in")
        time.sleep(1)  # let the bookshelf finish its first scan, and ToF start

        changes = [
            ("mb-001/in/rfid/3", '{"state": "correct"}', "rfid", {"port": 3, "rfid": "correct"}),
            ("mb-001/in/candle/1", '{"sensor_active": true}', "candle", {"port": 1, "sensor_active": True}),
            ("mb-006/in/book/4", '{"state": "out"}', "bookshelf", {"book": 4, "state": "out"}),
            ("mb-010/in/switch/8", '{"active": true}', "switch", {"port": 8, "active": True}),
            ("mb-010/in/tof/1", '{"distance_mm": 120}', "tof", {"port": 1, "distance_mm": 120}),
        ]
        for topic, payload, kind, expected in changes:
            publish("{}/{}".format(SIM, topic), payload)
            wait_until(event(topic.split("/")[0], kind, **expected))
        wait_until(lambda: view("mb-001")["rfid"]["3"] == "correct")
        wait_until(lambda: view("mb-010")["tof"]["1"] == 120)

        before = view("mb-001")
        publish(SIM + "/mb-001/in/rfid/1", '{"state": "correct"}')  # a candle port
        publish(SIM + "/mb-099/in/rfid/1", '{"state": "correct"}')  # no such board
        wait_until(lambda: len(received(SIM + "/_launcher/log")) == 2)
        assert view("mb-001") == before

        launcher.send_signal(signal.SIGINT)
        assert launcher.wait(timeout=10) == 0
        for board in ("mb-001", "mb-006", "mb-010"):
            wait_until(lambda: view(board) is None)  # retained view cleared
    finally:
        if launcher.poll() is None:
            os.killpg(launcher.pid, signal.SIGKILL)
        subscriber.kill()
        subscriber.wait()
    text = (tmp_path / "launcher.log").read_text()
    assert "Traceback" not in text and "stopped unexpectedly" not in text


def test_dial_combination_over_mqtt(broker, tmp_path):
    """Turn MB-006's dial through its combination (spec 7.2 and 9.3)."""
    config = {}
    exec((FIRMWARE / "firmware/morseboard/board_configs/mb_006.py").read_text(), config)
    knob = config["DOORKNOB_PUZZLE"]
    steps = knob["sequence"]
    log = tmp_path / "all.txt"
    with log.open("w") as output:
        subscriber = subprocess.Popen(
            [SUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1", "-v", "-t", "#"],
            stdout=output,
        )
    with (tmp_path / "launcher.log").open("w") as output:
        launcher = subprocess.Popen(
            [sys.executable, "-m", "virtualroom.launcher", "mb_006", "--port", str(broker)],
            cwd=REPO, env=dict(os.environ), start_new_session=True,
            stdout=output, stderr=subprocess.STDOUT,
        )

    def received(topic):
        lines = (line.partition(" ") for line in log.read_text().split("\n")[:-1])
        return [json.loads(p) for t, _, p in lines if t == topic and p.startswith("{")]

    def publish(topic, payload):
        subprocess.run(
            [PUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1", "-t", topic,
             "-m", json.dumps(payload)],
            check=True,
        )

    board = "morseflow/prodigy/cmcm/mb-006"
    sim = "morseflow-sim/prodigy/cmcm/mb-006"

    def reasons():
        return [e["data"]["reason"] for e in received(board + "/event")
                if e["event"] == "doorknob"]

    def angle():
        views = received(sim + "/view/inputs")
        return views[-1]["dial"] if views else None

    try:
        wait_until(lambda: angle() == 0 and received(board + "/state"))
        # Use the board file's combination, whatever has been saved in run/.
        settings = {k: knob[k] for k in (
            "sequence", "tolerance_degrees", "target_overturn_degrees",
            "direction_deadband_degrees", "clockwise_sign", "auto_reset_ms")}
        publish(board + "/cmd/doorknob/config", settings)
        wait_until(lambda: "configured" in reasons())

        moves = [((steps[0]["target"] - 30) % 360, "ccw")]
        moves += [(step["target"], step["direction"]) for step in steps]
        for target, direction in moves:
            publish(sim + "/in/dial",
                    {"angle_degrees": target, "rate_dps": 300, "direction": direction})
            wait_until(lambda: angle() == target)
            time.sleep(0.2)  # let the firmware read the final angle
        wait_until(lambda: "success" in reasons())
        views = [v["dial"] for v in received(sim + "/view/inputs")]
        assert len(set(views)) > len(moves)  # in-between angles were reported

        launcher.send_signal(signal.SIGINT)
        assert launcher.wait(timeout=10) == 0
    finally:
        if launcher.poll() is None:
            os.killpg(launcher.pid, signal.SIGKILL)
        subscriber.kill()
        subscriber.wait()
    text = (tmp_path / "launcher.log").read_text()
    assert "Traceback" not in text and "stopped unexpectedly" not in text
