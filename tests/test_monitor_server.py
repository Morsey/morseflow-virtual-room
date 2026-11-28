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

from monitor.__main__ import expected_boards, parse_args
from monitor.model import Model
from monitor.server import Monitor, make_server
from test_launcher_end_to_end import MOSQUITTO, PUB, REPO, find


@pytest.fixture
def web():
    model = Model("prodigy", "cmcm", ["mb-001"])
    connection = types.SimpleNamespace(host="localhost", error=None)
    server = make_server(Monitor(model, connection, "virtual"), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def request(method, path, headers=None, body=None):
        link = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        link.request(method, path, body, headers or {})
        return link.getresponse()

    yield types.SimpleNamespace(request=request, server=server, model=model)
    server.shutdown()
    server.server_close()


def test_listens_only_on_this_machine(web):
    assert web.server.server_address[0] == "127.0.0.1"


@pytest.mark.parametrize("path", ["/", "/monitor.js", "/monitor.css"])
def test_pages(web, path):
    response = web.request("GET", path)
    assert response.status == 200
    assert response.getheader("Content-Security-Policy") == "default-src 'self'"


def test_nothing_else_is_served(web):
    assert web.request("GET", "/server.py").status == 404


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_nothing_can_be_sent_to_the_monitor(web, method):
    assert web.request(method, "/api/send", body="{}").status == 501


@pytest.mark.parametrize(
    "headers", [{"Host": "evil.example"}, {"Origin": "http://evil.example"}]
)
def test_other_pages_are_refused(web, headers):
    assert web.request("GET", "/api/log", headers).status == 403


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


def test_defaults():
    args = parse_args([])
    assert (args.profile, args.port, args.web_port) == ("virtual", 1883, 8766)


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
