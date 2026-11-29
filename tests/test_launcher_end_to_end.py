"""Runs whole virtual boards against a temporary Mosquitto on this machine."""

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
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


def test_boards_can_be_stopped_started_and_restarted(broker, tmp_path):
    """The _launcher commands (spec 9.3)."""
    log = tmp_path / "all.txt"
    with log.open("w") as output:
        subscriber = subprocess.Popen(
            [SUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1", "-v", "-t", "#"],
            stdout=output,
        )
    with (tmp_path / "launcher.log").open("w") as output:
        launcher = subprocess.Popen(
            [sys.executable, "-m", "virtualroom.launcher", "mb_001", "--port", str(broker)],
            cwd=REPO, env=dict(os.environ), start_new_session=True,
            stdout=output, stderr=subprocess.STDOUT,
        )

    def received(topic):
        lines = (line.partition(" ") for line in log.read_text().split("\n")[:-1])
        return [
            json.loads(p) if p.startswith("{") else None
            for t, _, p in lines if t == topic
        ]

    def latest(topic):
        found = received(topic)
        return found[-1] if found else None

    def publish(topic, payload):
        subprocess.run(
            [PUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1", "-t", topic,
             "-m", json.dumps(payload)],
            check=True,
        )

    status = SIM + "/_launcher/status"
    command = SIM + "/_launcher/cmd"

    def running(board):
        found = latest(status)
        return found["boards"][board]["running"] if found else None

    def online(board, expected="online"):
        found = latest("morseflow/prodigy/cmcm/{}/status".format(board))
        return bool(found) and found["status"] == expected

    def view(board):
        return latest("{}/{}/view/inputs".format(SIM, board))

    rfid = SIM + "/mb-001/in/rfid/3"
    try:
        wait_until(lambda: online("mb-001") and view("mb-001"))
        assert set(latest(status)["boards"]) == {n.replace("_", "-") for n in ALL_BOARDS}
        assert running("mb-001") is True and running("mb-005") is False
        publish(rfid, {"state": "correct"})
        wait_until(lambda: view("mb-001")["rfid"]["3"] == "correct")

        publish(command, {"stop": "mb-001"})
        wait_until(lambda: running("mb-001") is False and online("mb-001", "offline"))
        wait_until(lambda: view("mb-001") is None)
        publish(rfid, {"state": "wrong"})
        wait_until(lambda: "not running" in latest(SIM + "/_launcher/log")["reason"])

        publish(command, {"start": "mb-001"})
        wait_until(lambda: running("mb-001") and online("mb-001"))
        wait_until(lambda: view("mb-001"))
        assert view("mb-001")["rfid"]["3"] == "no_card"  # back to the defaults

        offline_before = len(received("morseflow/prodigy/cmcm/mb-001/status"))
        publish(command, {"restart": "mb-001"})
        wait_until(lambda: len(received("morseflow/prodigy/cmcm/mb-001/status"))
                   >= offline_before + 2)
        wait_until(lambda: online("mb-001") and view("mb-001"))
        publish(rfid, {"state": "correct"})
        wait_until(lambda: view("mb-001")["rfid"]["3"] == "correct")

        publish(command, {"start": "mb-005"})  # not launched at the start
        wait_until(lambda: running("mb-005") and online("mb-005"))

        for board in ("mb-001", "mb-005"):
            publish(command, {"stop": board})
        wait_until(lambda: not running("mb-001") and not running("mb-005"))
        assert launcher.poll() is None  # still there with nothing running

        launcher.send_signal(signal.SIGINT)
        assert launcher.wait(timeout=10) == 0
        wait_until(lambda: latest(status) is None)  # status cleared
    finally:
        if launcher.poll() is None:
            os.killpg(launcher.pid, signal.SIGKILL)
        subscriber.kill()
        subscriber.wait()
    with pytest.raises(ProcessLookupError):
        os.killpg(launcher.pid, 0)
    text = (tmp_path / "launcher.log").read_text()
    assert "Traceback" not in text and "stopped unexpectedly" not in text


def test_reload_configs_and_clear_saved_state(broker, tmp_path):
    """Works on a copy of the firmware, with a made-up board, mb-999."""
    source = FIRMWARE / "firmware" / "morseboard"
    copy = tmp_path / "MorseFlow" / "firmware" / "morseboard"
    shutil.copytree(source, copy, ignore=shutil.ignore_patterns("__pycache__"))
    work_dir = REPO / "run" / "mb-999"
    assert not work_dir.exists(), "remove run/mb-999 before testing"
    log = tmp_path / "all.txt"
    with log.open("w") as output:
        subscriber = subprocess.Popen(
            [SUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1", "-v", "-t", "#"],
            stdout=output,
        )
    with (tmp_path / "launcher.log").open("w") as output:
        launcher = subprocess.Popen(
            [sys.executable, "-m", "virtualroom.launcher", "mb_005", "--port",
             str(broker), "--firmware", str(tmp_path / "MorseFlow")],
            cwd=REPO, env=dict(os.environ), start_new_session=True,
            stdout=output, stderr=subprocess.STDOUT,
        )

    def latest(topic):
        lines = (line.partition(" ") for line in log.read_text().split("\n")[:-1])
        found = [p for t, _, p in lines if t == topic and p.startswith("{")]
        return json.loads(found[-1]) if found else {}

    def command(payload):
        subprocess.run(
            [PUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1",
             "-t", SIM + "/_launcher/cmd", "-m", json.dumps(payload)],
            check=True,
        )

    def boards():
        return latest(SIM + "/_launcher/status").get("boards", {})

    def logged():
        return latest(SIM + "/_launcher/log")

    try:
        wait_until(lambda: boards().get("mb-005", {}).get("running"))
        new_config = copy / "board_configs" / "mb_999.py"
        new_config.write_text('BOARD_ID = "mb-005"\n')  # an ID already in use
        command({"reload_configs": True})
        wait_until(lambda: "more than one board" in logged().get("reason", ""))
        assert "mb-999" not in boards()

        new_config.write_text('BOARD_ID = "mb-999"\n')
        command({"reload_configs": True})
        wait_until(lambda: "mb-999" in boards())
        assert boards()["mb-005"]["running"] is True  # left alone
        command({"start": "mb-999"})
        wait_until(lambda: latest("morseflow/prodigy/cmcm/mb-999/status")
                   .get("status") == "online")

        saved = work_dir / "doorknob_config.json"
        saved.write_text("{}")
        command({"clear_state": "mb-999"})
        wait_until(lambda: "cleared saved state" in logged().get("message", ""))
        assert not saved.exists()

        launcher.send_signal(signal.SIGINT)
        assert launcher.wait(timeout=10) == 0
    finally:
        if launcher.poll() is None:
            os.killpg(launcher.pid, signal.SIGKILL)
        subscriber.kill()
        subscriber.wait()
        shutil.rmtree(work_dir, ignore_errors=True)
    assert "Traceback" not in (tmp_path / "launcher.log").read_text()


def test_network_and_sensor_faults(broker, tmp_path):
    """Faults inside a board (spec 9.2), seen as Node-RED would see them."""
    log = tmp_path / "all.txt"
    with log.open("w") as output:
        subscriber = subprocess.Popen(
            [SUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1", "-v", "-t", "#"],
            stdout=output,
        )
    with (tmp_path / "launcher.log").open("w") as output:
        launcher = subprocess.Popen(
            [sys.executable, "-m", "virtualroom.launcher", "mb_007", "--port", str(broker)],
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

    board = "morseflow/prodigy/cmcm/mb-007"
    sim = SIM + "/mb-007"

    def statuses():
        return [s["status"] for s in received(board + "/status")]

    def tof_statuses():
        return [e["data"]["status"] for e in received(board + "/event") if e["event"] == "tof"]

    def faults():
        views = received(sim + "/view/inputs")
        return views[-1].get("faults") if views else None

    try:
        wait_until(lambda: tof_statuses() == ["ready"])
        publish(sim + "/fault/tof/4", {"enabled": True})
        wait_until(lambda: tof_statuses()[-1] == "error")
        publish(sim + "/fault/tof/4", {"enabled": False})
        wait_until(lambda: tof_statuses()[-1] == "ready")

        seen = len(statuses())
        publish(sim + "/fault/network", {"enabled": True, "duration_ms": 2000})
        wait_until(lambda: "offline" in statuses()[seen:])
        wait_until(lambda: faults() == {"network": True})
        wait_until(lambda: statuses()[-1] == "online")  # reconnected by itself
        wait_until(lambda: faults() is None)
        publish(board + "/cmd/relay", {"enabled": True})  # listening again
        wait_until(lambda: received(board + "/state")[-1]["state"]["relay_enabled"])

        launcher.send_signal(signal.SIGINT)
        assert launcher.wait(timeout=10) == 0
    finally:
        if launcher.poll() is None:
            os.killpg(launcher.pid, signal.SIGKILL)
        subscriber.kill()
        subscriber.wait()
    text = (tmp_path / "launcher.log").read_text()
    assert "Traceback" not in text and "stopped unexpectedly" not in text


def test_crash_and_power_faults(broker, tmp_path):
    """Takes about a minute: it waits for the broker's real keepalive timeout."""
    log = tmp_path / "all.txt"
    with log.open("w") as output:
        subscriber = subprocess.Popen(
            [SUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1", "-v", "-t", "#"],
            stdout=output,
        )
    with (tmp_path / "launcher.log").open("w") as output:
        launcher = subprocess.Popen(
            [sys.executable, "-m", "virtualroom.launcher", "mb_005", "--port", str(broker)],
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

    def fault(mode, enabled):
        publish(SIM + "/mb-005/fault/offline", {"mode": mode, "enabled": enabled})

    def statuses():
        found = received("morseflow/prodigy/cmcm/mb-005/status")
        return [s["status"] for s in found]

    def board():
        found = received(SIM + "/_launcher/status")
        return found[-1]["boards"]["mb-005"] if found else None

    try:
        # The firmware publishes "online" more than once as it starts.
        wait_until(lambda: statuses() and statuses()[-1] == "online")
        time.sleep(1)

        fault("crash", True)
        wait_until(lambda: statuses()[-1] == "offline", 5)  # Last Will at once
        wait_until(lambda: board() == {"running": False, "fault": "crash"})
        fault("crash", False)
        wait_until(lambda: statuses()[-1] == "online" and board() == {"running": True})

        time.sleep(1)  # let it finish connecting
        seen = len(statuses())
        began = time.monotonic()
        fault("power", True)
        wait_until(lambda: board() == {"running": True, "fault": "power"})
        wait_until(lambda: "offline" in statuses()[seen:], 75)
        # Keepalive 30 s: the broker waits about one and a half times that.
        assert time.monotonic() - began > 15
        fault("power", False)
        wait_until(lambda: statuses()[-1] == "online", 30)  # reconnects itself

        fault("power", True)
        wait_until(lambda: board() == {"running": True, "fault": "power"})
        launcher.send_signal(signal.SIGINT)  # exit while frozen
        assert launcher.wait(timeout=10) == 0
    finally:
        if launcher.poll() is None:
            os.killpg(launcher.pid, signal.SIGKILL)
        subscriber.kill()
        subscriber.wait()
    with pytest.raises(ProcessLookupError):
        os.killpg(launcher.pid, 0)
    text = (tmp_path / "launcher.log").read_text()
    assert "Traceback" not in text and "stopped unexpectedly" not in text


def test_the_control_panel_drives_a_board(broker, messages, tmp_path):
    """Browser request, to panel, to launcher, to the firmware's own event."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        web_port = probe.getsockname()[1]
    processes = []
    with (tmp_path / "processes.log").open("w") as output:
        for command in (
            ["virtualroom.launcher", "mb_001"],
            ["panel", "--web-port", str(web_port)],
        ):
            processes.append(subprocess.Popen(
                [sys.executable, "-m", *command, "--port", str(broker)],
                cwd=REPO, env=dict(os.environ), start_new_session=True,
                stdout=output, stderr=subprocess.STDOUT,
            ))

    def api(path, body=None):
        request = urllib.request.Request(
            "http://127.0.0.1:{}{}".format(web_port, path),
            data=json.dumps(body).encode() if body else None,
            headers={"Content-Type": "application/json"},
        )
        return urllib.request.urlopen(request, timeout=3)

    def state():
        try:
            with api("/api/events") as stream:
                return json.loads(stream.readline()[len(b"data: "):])
        except OSError:
            return None

    def events():
        return [p for t, p in messages() if t.endswith("mb-001/event")]

    try:
        wait_until(lambda: (state() or {}).get("views", {}).get("mb-001"))
        wait_until(lambda: any(t.endswith("mb-001/state") for t, _ in messages()))
        api("/api/send", {"topic": SIM + "/mb-001/in/rfid/3",
                          "payload": {"state": "correct"}}).close()
        wait_until(lambda: any(e["data"].get("rfid") == "correct" for e in events()))
        wait_until(lambda: state()["views"]["mb-001"]["rfid"]["3"] == "correct")
        for process in reversed(processes):
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
    finally:
        for process in processes:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
    assert "Traceback" not in (tmp_path / "processes.log").read_text()


def test_fired_outputs_are_published(broker, tmp_path):
    """A real command to a board, then what its hardware did (for Node-RED)."""
    log = tmp_path / "sim.txt"
    with log.open("w") as output:
        subscriber = subprocess.Popen(
            [SUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1", "-v", "-t", SIM + "/#"],
            stdout=output,
        )
    with (tmp_path / "launcher.log").open("w") as output:
        launcher = subprocess.Popen(
            [sys.executable, "-m", "virtualroom.launcher", "mb_002", "mb_003",
             "--port", str(broker)],
            cwd=REPO, env=dict(os.environ), start_new_session=True,
            stdout=output, stderr=subprocess.STDOUT,
        )

    def received(suffix):
        found = []
        for line in log.read_text().split("\n")[:-1]:
            topic, _, payload = line.partition(" ")
            if topic == "{}/{}".format(SIM, suffix):
                empty = payload in ("", "(null)")
                found.append(None if empty else json.loads(payload))
        return found

    def command(topic, payload):
        subprocess.run(
            [PUB, "-h", "127.0.0.1", "-p", str(broker), "-q", "1",
             "-t", "morseflow/prodigy/cmcm/" + topic, "-m", payload],
            check=True,
        )

    def fired(board, name):
        changes = received(board + "/view/fired")
        return [c for c in changes if c["name"] == name]

    try:
        for board in ("mb-002", "mb-003"):
            wait_until(lambda: received(board + "/view/outputs"))
        time.sleep(2)  # let both boards connect and subscribe

        command("mb-002/cmd/demon_knocker/2", '{"knock": true}')
        wait_until(lambda: len(fired("mb-002", "knocker 2")) == 2)
        on, off = fired("mb-002", "knocker 2")
        assert (on["value"], off["value"]) == (True, False)
        assert 100 <= off["ms"] <= 300

        command("mb-003/cmd/latch_lock/12", '{"open": true}')
        wait_until(lambda: len(fired("mb-003", "lock 12")) == 2)
        assert received("mb-003/view/outputs")[-1]["lock 12"]["value"] is False

        launcher.send_signal(signal.SIGINT)
        assert launcher.wait(timeout=10) == 0
        for board in ("mb-002", "mb-003"):
            wait_until(lambda: received(board + "/view/outputs")[-1] is None)
    finally:
        if launcher.poll() is None:
            os.killpg(launcher.pid, signal.SIGKILL)
        subscriber.kill()
        subscriber.wait()
    text = (tmp_path / "launcher.log").read_text()
    assert "Traceback" not in text and "stopped unexpectedly" not in text
