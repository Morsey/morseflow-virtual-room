import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import types

import pytest

from monitor.__main__ import connection_maker, expected_boards, parse_args
from monitor.commands import Commander
from monitor.model import Model
from monitor.server import Monitor, make_server
from test_launcher_end_to_end import MOSQUITTO, PUB, REPO, find


@pytest.fixture
def web():
    model = Model("prodigy", "cmcm", ["mb-001"])
    published = []
    client = types.SimpleNamespace(
        is_connected=lambda: True,
        publish=lambda *args, **kwargs: published.append(args)
        or types.SimpleNamespace(rc=0),
    )
    commander = Commander(model, None, "virtual", "prodigy", "cmcm")
    made = []

    def connect(profile):
        """A stand-in connection: nothing touches the network."""
        link = types.SimpleNamespace(
            profile=profile, client=client, error=None, started=0, stopped=0,
            host="localhost" if profile == "virtual" else "cmcm.local",
        )
        link.start = lambda: setattr(link, "started", link.started + 1)
        link.stop = lambda: setattr(link, "stopped", link.stopped + 1)
        made.append(link)
        return link

    server = make_server(Monitor(model, connect, commander, "virtual"), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def request(method, path, headers=None, body=None):
        link = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        link.request(method, path, body, headers or {})
        return link.getresponse()

    def post(path, body, headers=None):
        headers = headers or {"Content-Type": "application/json"}
        response = request("POST", path, headers, json.dumps(body))
        return response.status, json.loads(response.read())

    yield types.SimpleNamespace(request=request, server=server, model=model,
                                post=post, published=published, made=made)
    server.shutdown()
    server.server_close()


def test_listens_only_on_this_machine(web):
    assert web.server.server_address[0] == "127.0.0.1"


@pytest.mark.parametrize(
    "path",
    ["/", "/monitor.js", "/commands.js", "/icons.js", "/tiles.js", "/monitor.css"],
)
def test_pages(web, path):
    response = web.request("GET", path)
    assert response.status == 200
    assert response.getheader("Content-Security-Policy") == "default-src 'self'"


def test_nothing_else_is_served(web):
    assert web.request("GET", "/server.py").status == 404


def ready(web):
    """A connected monitor with one online board."""
    web.model.set_connected(True)
    root = "morseflow/prodigy/cmcm/mb-001"
    web.model.on_message(root + "/status", b'{"status": "online"}', False)
    web.model.on_message(root + "/state", b'{"state": {"ports": {}}}', False)


RELAY = {"board": "mb-001", "action": "relay", "values": {"enabled": True},
         "profile": "virtual"}
ARM = {"armed": True, "profile": "virtual"}


def test_a_command_needs_arming_first(web):
    ready(web)
    status, reply = web.post("/api/command", RELAY)
    assert status == 400 and "not armed" in reply["error"]
    status, reply = web.post("/api/arm", ARM)
    assert status == 200 and reply["armed_seconds"] > 290
    status, reply = web.post("/api/command", RELAY)
    assert status == 200
    assert reply["sent"] == "morseflow/prodigy/cmcm/mb-001/cmd/relay"
    assert len(web.published) == 1
    assert web.post("/api/arm", {"armed": False}) == (200, {"armed_seconds": None})
    assert web.post("/api/command", RELAY)[0] == 400


def test_confirmation_is_asked_for(web):
    ready(web)
    web.post("/api/arm", ARM)
    command = dict(RELAY, action="status", values={})
    status, reply = web.post("/api/command", command)
    assert status == 409 and "drop its connection" in reply["confirm"]
    assert web.post("/api/command", dict(command, confirmed="yes"))[0] == 409
    assert web.published == []
    assert web.post("/api/command", dict(command, confirmed=True))[0] == 200


@pytest.mark.parametrize(
    "headers, status",
    [
        ({"Content-Type": "application/json", "Origin": "http://evil.example"}, 403),
        ({"Content-Type": "application/json", "Host": "evil.example"}, 403),
        ({"Content-Type": "text/plain"}, 415),
    ],
)
def test_other_pages_cannot_arm_or_command(web, headers, status):
    ready(web)
    response = web.request("POST", "/api/arm", headers, json.dumps(ARM))
    assert response.status == status
    assert web.server.monitor.commander.armed_seconds() is None


@pytest.mark.parametrize("body", ["junk", "[]", "x" * 30000])
def test_bad_requests(web, body):
    try:
        response = web.request(
            "POST", "/api/command", {"Content-Type": "application/json"}, body)
    except OSError:  # an oversized body may be cut off
        return
    assert response.status == 400


@pytest.mark.parametrize("method, path, status", [
    ("POST", "/api/send", 404), ("PUT", "/api/command", 501),
    ("DELETE", "/api/arm", 501),
])
def test_nothing_else_is_accepted(web, method, path, status):
    assert web.request(method, path, body="{}").status == status


@pytest.mark.parametrize(
    "headers", [{"Host": "evil.example"}, {"Origin": "http://evil.example"}]
)
def test_other_pages_are_refused(web, headers):
    assert web.request("GET", "/api/log", headers).status == 403


@pytest.fixture
def open_web():
    """A server open to the network. Only pages are asked for, no room."""
    server = make_server(None, 0, network=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def get(name, origin=None):
        link = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        headers = {"Host": "{}:{}".format(name, port)}
        if origin:
            headers["Origin"] = "http://{}:{}".format(origin, port)
        link.request("GET", "/", headers=headers)
        return link.getresponse().status

    yield types.SimpleNamespace(server=server, get=get)
    server.shutdown()
    server.server_close()


OWN = socket.gethostname().split(".")[0]


@pytest.mark.parametrize("name", ["localhost", OWN, OWN + ".local", "192.168.1.20"])
def test_network_option_answers_to_this_machine(open_web, name):
    assert open_web.server.server_address[0] == "0.0.0.0"
    assert open_web.get(name) == 200
    assert open_web.get(name, origin=name) == 200


def test_network_option_still_refuses_other_sites(open_web):
    assert open_web.get("evil.example") == 403
    assert open_web.get("192.168.1.20", origin="evil.example") == 403


def test_network_names_are_refused_without_the_option(web):
    port = web.server.server_address[1]
    host = {"Host": "{}.local:{}".format(OWN, port)}
    assert web.request("GET", "/", host).status == 403


def test_event_stream(web):
    first = web.request("GET", "/api/events").readline()
    data = json.loads(first[len(b"data: "):])
    assert data["profile"] == "virtual" and data["host"] == "localhost"
    assert data["boards"]["mb-001"]["health"] == "never heard from"


def test_whole_log(web):
    web.model.on_message("morseflow/prodigy/cmcm/mb-001/event",
                         b'{"event": "rfid", "data": {}}', False)
    body = json.loads(web.request("GET", "/api/log").read())
    assert body["events"][0]["event"] == "rfid"


def test_switching_rooms_starts_afresh_and_disarmed(web):
    ready(web)
    web.model.on_message("morseflow/prodigy/cmcm/mb-005/event",
                         b'{"event": "rfid", "data": {}}', False)
    web.post("/api/arm", ARM)
    first = web.made[0]
    assert web.post("/api/profile", {"profile": "real"}) == (200, {"profile": "real"})
    assert (first.stopped, web.made[1].started) == (1, 1)
    data = web.server.monitor.snapshot()
    assert (data["profile"], data["host"]) == ("real", "cmcm.local")
    assert data["armed_seconds"] is None and data["events"] == []
    assert list(data["boards"]) == ["mb-001"]  # the unlisted board is gone
    assert data["boards"]["mb-001"]["health"] == "never heard from"
    assert web.server.monitor.commander.profile == "real"
    web.post("/api/profile", {"profile": "virtual"})
    assert [link.profile for link in web.made] == ["virtual", "real", "virtual"]


def test_switching_to_the_same_room_changes_nothing(web):
    ready(web)
    web.post("/api/arm", ARM)
    assert web.post("/api/profile", {"profile": "virtual"})[0] == 200
    assert len(web.made) == 1 and web.made[0].stopped == 0
    assert web.server.monitor.commander.armed_seconds() is not None


@pytest.mark.parametrize("body", [{}, {"profile": "cmcm.local"}, {"profile": 5},
                                  {"profile": ["real"]}])
def test_only_known_rooms(web, body):
    try:
        status, _ = web.post("/api/profile", body)
    except OSError:
        pytest.fail("the server dropped the request")
    assert status == 400 and len(web.made) == 1


def test_arming_the_real_room_still_needs_confirming(web):
    web.post("/api/profile", {"profile": "real"})
    ready(web)
    arm = {"armed": True, "profile": "real"}
    status, reply = web.post("/api/arm", arm)
    assert status == 409 and "REAL ROOM" in reply["confirm"]
    assert web.post("/api/arm", dict(arm, confirmed=True))[0] == 200


@pytest.mark.parametrize("stale", ["virtual", None])
def test_a_page_showing_the_other_room_cannot_act(web, stale):
    web.post("/api/profile", {"profile": "real"})
    ready(web)
    web.post("/api/arm", {"armed": True, "profile": "real", "confirmed": True})
    command = dict(RELAY, profile=stale, confirmed=True)
    status, reply = web.post("/api/command", command)
    assert status == 400 and "showing the real room" in reply["error"]
    assert web.published == []
    status, _ = web.post("/api/arm", {"armed": True, "profile": stale,
                                      "confirmed": True})
    assert status == 400
    # Disarming is always allowed, whatever the page shows.
    assert web.post("/api/arm", {"armed": False})[0] == 200


def test_only_the_real_room_is_given_the_login(monkeypatch):
    monkeypatch.setenv("MONITOR_MQTT_USERNAME", "u")
    monkeypatch.setenv("MONITOR_MQTT_PASSWORD", "test-only")
    connect = connection_maker(parse_args([]), Model("prodigy", "cmcm"))
    # Made but never started, so nothing is connected to.
    assert connect("virtual").client._username is None
    assert connect("real").client._username == b"u"
    assert connect("real").hosts == ["cmcm.local", "cmcm"]


def test_defaults():
    args = parse_args([])
    assert (args.profile, args.port, args.web_port) == ("virtual", 1883, 8766)
    assert args.network is False


@pytest.mark.parametrize(
    "argv", [["--profile", "other"], ["--room", "+"], ["--site", "a/b"],
             ["--name", "#"], ["--host", "x"]],
)
def test_bad_options(argv):
    with pytest.raises(SystemExit):
        parse_args(argv)


def test_missing_firmware_is_not_fatal(tmp_path):
    boards, notice = expected_boards(parse_args(["--firmware", str(tmp_path)]))
    assert boards == [] and "only boards heard from" in notice


@pytest.mark.skipif(
    not (MOSQUITTO and PUB and find("mosquitto_sub")
         and (REPO.parent / "MorseFlow/firmware").is_dir()),
    reason="needs Mosquitto and the MorseFlow repo",
)
def test_monitor_beside_the_virtual_room_sends_nothing(tmp_path):
    ports = []
    for _ in range(2):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            ports.append(probe.getsockname()[1])
    broker_port, web_port = ports
    config = tmp_path / "broker.conf"
    # The broker logs every message it receives, with who sent it.
    config.write_text(
        "listener {} 127.0.0.1\nallow_anonymous true\npersistence false\n"
        "log_dest file {}\nlog_type all\n".format(broker_port, tmp_path / "broker.log")
    )
    processes = [subprocess.Popen([MOSQUITTO, "-c", str(config)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
    time.sleep(0.5)
    with (tmp_path / "output.log").open("w") as output:
        for command in (["monitor", "--web-port", str(web_port)],
                        ["virtualroom.launcher", "mb_001"]):
            processes.append(subprocess.Popen(
                [sys.executable, "-m", *command, "--port", str(broker_port)],
                cwd=REPO, env=dict(os.environ), start_new_session=True,
                stdout=output, stderr=subprocess.STDOUT,
            ))

    def snapshot():
        try:
            link = http.client.HTTPConnection("127.0.0.1", web_port, timeout=3)
            link.request("GET", "/api/events")
            line = link.getresponse().readline()
            link.close()
            return json.loads(line[len(b"data: "):])
        except OSError:
            return None

    def wait_for(condition):
        end = time.monotonic() + 20
        while time.monotonic() < end:
            data = snapshot()
            if data and condition(data["boards"]["mb-001"], data):
                return data
            time.sleep(0.2)
        pytest.fail("timed out; last: {}".format(snapshot()))

    def publish(topic, payload):
        subprocess.run([PUB, "-h", "127.0.0.1", "-p", str(broker_port), "-q", "1",
                        "-t", topic, "-m", payload], check=True)

    try:
        wait_for(lambda b, d: b["health"] == "online" and b["state"])
        publish("morseflow-sim/prodigy/cmcm/mb-001/in/rfid/3", '{"state": "correct"}')
        data = wait_for(lambda b, d: b["state"]["ports"]["3"]["rfid"] == "correct")
        assert data["events"][0]["event"] == "rfid"
        assert data["boards"]["mb-006"]["health"] == "never heard from"
        publish("morseflow-sim/prodigy/cmcm/mb-001/fault/offline",
                '{"mode": "crash", "enabled": true}')
        wait_for(lambda b, d: b["health"] == "offline")
        for process in reversed(processes[1:]):
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
    finally:
        for process in processes[::-1]:
            if process.poll() is None:
                process.kill()
                process.wait()
    broker_log = (tmp_path / "broker.log").read_text()
    assert "as room-monitor" in broker_log
    assert "Received PUBLISH from mb-001" in broker_log  # the log does show these
    assert "Received PUBLISH from room-monitor" not in broker_log
    assert "Traceback" not in (tmp_path / "output.log").read_text()


@pytest.mark.skipif(
    not (MOSQUITTO and PUB and (REPO.parent / "MorseFlow/firmware").is_dir()),
    reason="needs Mosquitto and the MorseFlow repo",
)
def test_commands_act_on_the_virtual_room(tmp_path):
    """Every kind of command, through the monitor, to the real firmware."""
    ports = []
    for _ in range(2):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            ports.append(probe.getsockname()[1])
    broker_port, web_port = ports
    config = tmp_path / "broker.conf"
    config.write_text(
        "listener {} 127.0.0.1\nallow_anonymous true\npersistence false\n"
        "log_dest file {}\nlog_type all\n".format(broker_port, tmp_path / "broker.log")
    )
    processes = [subprocess.Popen([MOSQUITTO, "-c", str(config)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
    time.sleep(0.5)
    boards = ["mb_002", "mb_004", "mb_006", "mb_007"]
    with (tmp_path / "output.log").open("w") as output:
        for command in (["monitor", "--web-port", str(web_port)],
                        ["virtualroom.launcher", *boards]):
            processes.append(subprocess.Popen(
                [sys.executable, "-m", *command, "--port", str(broker_port)],
                cwd=REPO, env=dict(os.environ), start_new_session=True,
                stdout=output, stderr=subprocess.STDOUT,
            ))

    def call(method, path, body=None):
        link = http.client.HTTPConnection("127.0.0.1", web_port, timeout=3)
        link.request(method, path, body and json.dumps(body),
                     {"Content-Type": "application/json"})
        response = link.getresponse()
        if path == "/api/events":
            result = json.loads(response.readline()[len(b"data: "):])
        else:
            result = (response.status, json.loads(response.read()))
        link.close()
        return result

    def wait_for(condition):
        end = time.monotonic() + 20
        while time.monotonic() < end:
            try:
                data = call("GET", "/api/events")
                if condition(data["boards"]):
                    return data
            except (OSError, KeyError, TypeError):
                pass  # not there yet
            time.sleep(0.2)
        pytest.fail("timed out waiting for the monitor")

    def command(board, action, **values):
        confirmed = values.pop("confirmed", False)
        status, reply = call("POST", "/api/command", {
            "board": board, "action": action, "values": values,
            "confirmed": confirmed, "profile": "virtual",
        })
        assert status == 200, (action, reply)
        time.sleep(0.4)  # one at a time, as a person would (spec 4.4)

    def port(board, number):
        return lambda b: b[board]["state"]["ports"][str(number)]

    def sees(board, number, check):
        wait_for(lambda b: check(port(board, number)(b)))

    ids = [name.replace("_", "-") for name in boards]
    try:
        wait_for(lambda b: all(b[i]["health"] == "online" and b[i]["state"] for i in ids))
        assert call("POST", "/api/arm", {"armed": True, "profile": "virtual"})[0] == 200

        command("mb-002", "led", knocker=1, pixel=[9, 8, 7])
        sees("mb-002", 1, lambda p: p["pixel"] == [9, 8, 7])
        command("mb-002", "led_off", knocker=1)
        sees("mb-002", 1, lambda p: p["pixel"] == [0, 0, 0])
        command("mb-002", "knock", knocker=2, knocks=20, knock_ms=200)
        wait_for(lambda b: b["mb-002"]["state"]["sequence"]["active"])
        command("mb-002", "sequence_stop")
        wait_for(lambda b: not b["mb-002"]["state"]["sequence"]["active"])
        command("mb-002", "sequence",
                steps='[{"action": "led", "led": 3, "pixel": [4, 5, 6]}]')
        sees("mb-002", 3, lambda p: p["pixel"] == [4, 5, 6])
        command("mb-002", "knocker_off", knocker=3)

        command("mb-004", "latch", lock=4)
        wait_for(lambda b: any("lock 4 pulsed" in a["text"]
                               for a in b["mb-004"]["activity"]))
        command("mb-004", "clock", port=8, show="on", numbers=[2, 5])
        sees("mb-004", 8, lambda p: p["numbers_on"] == [2, 5])
        command("mb-004", "clock_off", port=8)
        sees("mb-004", 8, lambda p: p["numbers_on"] == [])
        command("mb-004", "output", port=7, signal="a", value="high")
        sees("mb-004", 7, lambda p: p["a"] is True)
        command("mb-004", "relay", enabled=True)
        wait_for(lambda b: b["mb-004"]["state"]["relay_enabled"] is True)
        command("mb-004", "power", enabled=False, confirmed=True)
        wait_for(lambda b: b["mb-004"]["state"]["prop_5v_enabled"] is False)

        command("mb-007", "candle", port=1, on=True)
        sees("mb-007", 1, lambda p: p["candle_on"] is True)
        command("mb-007", "candle", port=1, on=False)
        sees("mb-007", 1, lambda p: p["candle_on"] is False)
        command("mb-007", "audio", volume=7, track=2)
        wait_for(lambda b: b["mb-007"]["audio"] == {"track": 2, "volume": 7})
        command("mb-007", "audio", stop=True)
        wait_for(lambda b: b["mb-007"]["audio"]["track"] is None)

        command("mb-006", "dial_config", sequence='[{"target": 45}]', save=False)
        wait_for(lambda b: b["mb-006"]["state"]["doorknob"]["step_count"] == 1)
        command("mb-006", "dial_reset")
        data = call("GET", "/api/events")
        assert any(e["data"].get("reason") == "reset" for e in data["events"])

        # Status refresh: the known firmware fault, reproduced (see STATUS.md).
        command("mb-002", "status", confirmed=True)
        deadline = time.monotonic() + 10
        while "connection lost" not in (tmp_path / "output.log").read_text():
            assert time.monotonic() < deadline
            time.sleep(0.2)

        for process in reversed(processes[1:]):
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
    finally:
        for process in processes[::-1]:
            if process.poll() is None:
                process.kill()
                process.wait()
    log = (tmp_path / "broker.log").read_text()
    sent = [line for line in log.splitlines()
            if "Received PUBLISH from room-monitor" in line]
    assert len(sent) == 19  # one for each command above
    for line in sent:
        assert "(d0, q0, r0" in line and "/cmd/" in line, line
        assert "morseflow-sim" not in line
    assert "Traceback" not in (tmp_path / "output.log").read_text()
