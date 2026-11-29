import http.client
import json
import threading
import types

import pytest

from panel import bridge as bridge_module
from panel.__main__ import main, parse_args
from panel.bridge import Bridge
from panel.server import Panel, Rejected, make_server
from virtualroom.launcher.guard import UnsafeBroker

SIM = "morseflow-sim/prodigy/cmcm"
LAYOUTS = {"mb-001": {"id": "mb-001", "site": "prodigy", "room": "cmcm", "inputs": []}}


class FakeClient:
    def __init__(self):
        self.published, self.subscribed, self.connected_to = [], [], None

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload, qos, retain))

    def subscribe(self, topic, qos=0):
        self.subscribed.append(topic)

    def connect_async(self, host, port):
        self.connected_to = (host, port)

    def loop_start(self):
        pass

    loop_stop = disconnect = loop_start


@pytest.fixture
def bridge():
    result = Bridge(1883, client=FakeClient())
    result._on_connect(result.client, None, None, 0, None)
    return result


@pytest.fixture
def panel(bridge):
    return Panel(bridge, lambda: LAYOUTS)


def message(bridge, suffix, data):
    payload = b"" if data is None else json.dumps(data).encode()
    bridge.handle("{}/{}".format(SIM, suffix), payload)


# ---- the bridge


def test_connects_only_to_loopback_after_the_guard(monkeypatch):
    client = FakeClient()
    Bridge(1883, client=client).start()
    assert client.connected_to == ("127.0.0.1", 1883)

    def refuse(host, port):
        raise UnsafeBroker("no")

    monkeypatch.setattr(bridge_module, "check_broker", refuse)
    client = FakeClient()
    with pytest.raises(UnsafeBroker):
        Bridge(1883, client=client).start()
    assert client.connected_to is None


def test_subscribes_only_to_the_sim_channel(bridge):
    assert bridge.client.subscribed == ["morseflow-sim/+/+/#"]


def test_keeps_views_status_and_log(bridge):
    message(bridge, "mb-001/view/inputs", {"rfid": {"3": "correct"}})
    message(bridge, "_launcher/status", {"boards": {"mb-001": {"running": True}}})
    message(bridge, "_launcher/log", {"message": "hello"})
    assert bridge.snapshot() == {
        "connected": True,
        "boards": {"mb-001": {"running": True}},
        "views": {"mb-001": {"rfid": {"3": "correct"}}},
        "outputs": {},
        "changes": {},
        "log": [{"message": "hello"}],
        "firings": [],
        "firings_version": 1,
    }


def test_empty_messages_remove_state(bridge):
    message(bridge, "mb-001/view/inputs", {})
    message(bridge, "_launcher/status", {"boards": {}})
    message(bridge, "mb-001/view/inputs", None)
    message(bridge, "_launcher/status", None)
    assert bridge.snapshot()["views"] == {} and bridge.snapshot()["boards"] == {}


@pytest.mark.parametrize(
    "topic",
    [SIM + "/mb-001/in/rfid/3", SIM + "/_launcher/cmd", "morseflow/a/b/mb-001/status"],
)
def test_commands_and_other_topics_are_not_state(bridge, topic):
    updates = bridge.listen()
    updates.get_nowait()
    bridge.handle(topic, b"{}")
    assert updates.empty()


def test_listeners_get_the_current_state_then_changes(bridge):
    updates = bridge.listen()
    assert updates.get_nowait()["views"] == {}
    message(bridge, "mb-001/view/inputs", {"dial": 1})
    assert updates.get_nowait()["views"]["mb-001"] == {"dial": 1}
    bridge.stop_listening(updates)
    message(bridge, "mb-001/view/inputs", {"dial": 2})
    assert updates.empty()


def test_a_slow_listener_keeps_the_newest(bridge):
    updates = bridge.listen()
    for angle in range(100):
        message(bridge, "mb-001/view/inputs", {"dial": angle})
    last = None
    while not updates.empty():
        last = updates.get_nowait()
    assert last["views"]["mb-001"] == {"dial": 99}


def test_losing_the_broker_forgets_the_room(bridge):
    message(bridge, "mb-001/view/inputs", {})
    bridge._on_disconnect(bridge.client, None, None, 0, None)
    assert bridge.snapshot()["connected"] is False
    assert bridge.snapshot()["views"] == {}
    assert bridge.publish("t", "x") is False


def test_keeps_outputs_and_the_latest_change_to_each(bridge):
    message(bridge, "mb-001/view/outputs", {"relay": {"value": False}})
    message(bridge, "mb-001/view/fired", {"key": "relay", "value": True})
    first = bridge.snapshot()["changes"]["mb-001"]["relay"]
    message(bridge, "mb-001/view/fired", {"key": "relay", "value": False, "ms": 12.5})
    snapshot = bridge.snapshot()
    assert snapshot["outputs"] == {"mb-001": {"relay": {"value": False}}}
    latest = snapshot["changes"]["mb-001"]["relay"]
    assert latest["ms"] == 12.5 and "ms" not in first
    assert latest["n"] > first["n"]  # so the page can tell it is new


@pytest.mark.parametrize("how", ["board stops", "broker lost"])
def test_outputs_are_forgotten(bridge, how):
    message(bridge, "mb-001/view/outputs", {})
    message(bridge, "mb-001/view/fired", {"key": "relay"})
    if how == "board stops":
        message(bridge, "mb-001/view/outputs", None)
    else:
        bridge._on_disconnect(bridge.client, None, None, 0, None)
    snapshot = bridge.snapshot()
    assert snapshot["outputs"] == {} and snapshot["changes"] == {}


def test_the_firing_log_outlives_boards_and_the_broker(bridge):
    message(bridge, "mb-001/view/fired", {"key": "relay", "value": True})
    message(bridge, "mb-001/view/outputs", None)
    bridge._on_disconnect(bridge.client, None, None, 0, None)
    (entry,) = bridge.snapshot()["firings"]
    assert (entry["board"], entry["key"]) == ("mb-001", "relay")


# ---- what may be sent


@pytest.mark.parametrize(
    "suffix",
    ["mb-001/in/rfid/3", "mb-001/in/switch/7", "mb-001/in/candle/1",
     "mb-001/in/tof/4", "mb-001/in/book/10", "mb-001/in/dial",
     "mb-001/fault/offline", "mb-001/fault/network", "mb-001/fault/dial",
     "mb-001/fault/tof/4", "mb-001/fault/stuck/3", "_launcher/cmd"],
)
def test_sim_commands_are_published_without_retain(panel, suffix):
    panel.send("{}/{}".format(SIM, suffix), {"x": 1})
    assert panel.bridge.client.published == [
        ("{}/{}".format(SIM, suffix), '{"x": 1}', 1, False)
    ]


@pytest.mark.parametrize(
    "topic",
    [
        "morseflow/prodigy/cmcm/mb-001/cmd/relay",
        "morseflow/prodigy/cmcm/mb-001/status",
        SIM + "/mb-001/view/inputs",
        SIM + "/_launcher/status",
        SIM + "/_launcher/log",
        SIM + "/mb-001/in/port/3",
        SIM + "/mb-001/in/rfid/+",
        SIM + "/+/in/rfid/3",
        SIM + "/mb-001/in/rfid/3/x",
        SIM + "/mb-099/in/rfid/3",
        "morseflow-sim/prodigy/other/mb-001/in/rfid/3",
        "morseflow-sim/prodigy/other/_launcher/cmd",
        None,
    ],
)
def test_other_topics_are_refused(panel, topic):
    with pytest.raises(Rejected):
        panel.send(topic, {})
    assert panel.bridge.client.published == []


@pytest.mark.parametrize("payload", [None, "text", [1], 5])
def test_payload_must_be_an_object(panel, payload):
    with pytest.raises(Rejected):
        panel.send(SIM + "/mb-001/in/dial", payload)


def test_malformed_command_goes_to_a_known_board_only(panel):
    panel.malformed("mb-001")
    assert panel.bridge.client.published == [
        ("morseflow/prodigy/cmcm/mb-001/cmd/relay", "this is not JSON", 1, False)
    ]
    with pytest.raises(Rejected):
        panel.malformed("mb-001/cmd/power")


# ---- the web server


@pytest.fixture
def web(panel):
    server = make_server(panel, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    def request(method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        connection.request(method, path, body, headers or {})
        response = connection.getresponse()
        return response, response.read()

    yield types.SimpleNamespace(request=request, port=port, server=server, panel=panel)
    server.shutdown()
    server.server_close()


JSON = {"Content-Type": "application/json"}
GOOD = json.dumps({"topic": SIM + "/mb-001/in/dial", "payload": {"angle_degrees": 1}})


def test_listens_only_on_this_machine(web):
    assert web.server.server_address[0] == "127.0.0.1"


@pytest.mark.parametrize("path", ["/", "/panel.js", "/panel.css", "/outputs.js",
                                  "/firings.js"])
def test_pages_are_served(web, path):
    response, _ = web.request("GET", path)
    assert response.status == 200
    assert response.getheader("Content-Security-Policy") == "default-src 'self'"


@pytest.mark.parametrize("path", ["/server.py", "/../server.py", "/static/index.html"])
def test_nothing_else_is_served(web, path):
    assert web.request("GET", path)[0].status == 404


def test_layout(web):
    response, body = web.request("GET", "/api/layout")
    assert json.loads(body) == {"boards": [LAYOUTS["mb-001"]]}


def test_send(web):
    response, _ = web.request("POST", "/api/send", GOOD, JSON)
    assert response.status == 200
    assert len(web.panel.bridge.client.published) == 1


def test_send_from_the_panels_own_page(web):
    headers = dict(JSON, Origin="http://127.0.0.1:{}".format(web.port))
    assert web.request("POST", "/api/send", GOOD, headers)[0].status == 200


@pytest.mark.parametrize(
    "headers, status",
    [
        (dict(JSON, Origin="http://evil.example"), 403),
        (dict(JSON, Host="evil.example"), 403),
        ({"Content-Type": "text/plain"}, 415),
        ({}, 415),
    ],
)
def test_requests_from_elsewhere_are_refused(web, headers, status):
    assert web.request("POST", "/api/send", GOOD, headers)[0].status == status
    assert web.panel.bridge.client.published == []


def test_another_host_name_cannot_read_anything(web):
    assert web.request("GET", "/api/layout", headers={"Host": "evil.example"})[0].status == 403


@pytest.mark.parametrize("body", ["junk", "[]", '{"topic": "x"}', "x" * 20000])
def test_bad_requests(web, body):
    try:
        status = web.request("POST", "/api/send", body, JSON)[0].status
    except OSError:  # an oversized body may be cut off
        return
    assert status == 400


def test_clearing_the_firing_log(web):
    message(web.panel.bridge, "mb-001/view/fired", {"key": "relay", "value": True})
    updates = web.panel.bridge.listen()
    updates.get_nowait()
    response, _ = web.request("POST", "/api/clear_firings", "{}",
                              {"Content-Type": "application/json"})
    assert response.status == 200
    assert updates.get_nowait()["firings"] == []


def test_event_stream_sends_the_state(web):
    connection = http.client.HTTPConnection("127.0.0.1", web.port, timeout=3)
    connection.request("GET", "/api/events")
    response = connection.getresponse()
    assert response.getheader("Content-Type") == "text/event-stream"
    first = json.loads(response.readline()[len(b"data: "):])
    assert first["connected"] is True
    response.readline()
    message(web.panel.bridge, "mb-001/view/inputs", {"dial": 5})
    second = json.loads(response.readline()[len(b"data: "):])
    assert second["views"] == {"mb-001": {"dial": 5}}
    connection.close()


def test_no_broker_host_option():
    with pytest.raises(SystemExit):
        parse_args(["--host", "cmcm.local"])


def test_refuses_to_start_without_configs(tmp_path, capsys):
    assert main(["--firmware", str(tmp_path)]) == 2
    assert "cannot start" in capsys.readouterr().err
