import re
import types
from pathlib import Path

import pytest

from monitor.boards import populated_boards
from monitor.connection import Connection
from monitor.model import Model
from monitor.profiles import PROFILES, credentials

REPO = Path(__file__).resolve().parent.parent
FIRMWARE = REPO.parent / "MorseFlow/firmware/morseboard"


class FakeClient:
    """Stands in for the broker connection; nothing touches the network."""

    def __init__(self):
        self.connected_to, self.subscribed, self.login = [], [], None

    def username_pw_set(self, user, password):
        self.login = (user, password)

    def connect_async(self, host, port):
        self.connected_to.append((host, port))

    def subscribe(self, topics):
        self.subscribed.extend(topics)

    def loop_start(self):
        pass

    loop_stop = disconnect = loop_start

    def __getattr__(self, name):
        raise AssertionError("the monitor must not call " + name)


def make(profile="real", **options):
    model = Model("prodigy", "cmcm")
    client = FakeClient()
    connection = Connection(model, PROFILES[profile], 1883, "prodigy", "cmcm",
                            client=client, **options)
    connection.start()
    return connection, client, model


def test_profiles():
    assert PROFILES == {"virtual": ("localhost",), "real": ("cmcm.local", "cmcm")}


def test_subscribes_to_device_topics_only():
    connection, client, model = make()
    connection._on_connect(client, None, None, 0, None)
    assert [topic for topic, _qos in client.subscribed] == [
        "morseflow/prodigy/cmcm/+/status", "morseflow/prodigy/cmcm/+/state",
        "morseflow/prodigy/cmcm/+/event", "morseflow/prodigy/cmcm/+/cmd/#",
    ]
    assert model.connected is True
    lost = []
    connection.on_lost = lambda: lost.append(True)
    connection._on_disconnect(client, None, None, 7, None)
    assert model.connected is False and lost == [True]


def test_falls_back_to_the_next_address_and_round_again():
    connection, client, _ = make()
    for _ in range(3):
        connection._on_connect_fail(client, None)
    assert [host for host, _ in client.connected_to] == [
        "cmcm.local", "cmcm", "cmcm.local", "cmcm"
    ]
    assert connection.error == "cannot reach cmcm.local"


def test_a_refused_connection_is_reported_not_treated_as_connected():
    connection, client, model = make()
    connection._on_connect(client, None, None, 5, None)
    assert "refused" in connection.error
    assert model.connected is False and client.subscribed == []


def test_login_comes_from_the_environment():
    environment = {"MONITOR_MQTT_USERNAME": "u", "MONITOR_MQTT_PASSWORD": "test-only"}
    assert credentials(environment) == ("u", "test-only")
    assert credentials({}) == (None, None)
    assert make(login=("u", "test-only"))[1].login == ("u", "test-only")
    assert make()[1].login is None


@pytest.mark.parametrize(
    "name, expected", [(None, "room-monitor"), ("laptop", "room-monitor-laptop")]
)
def test_client_id(name, expected):
    connection = Connection(Model("a", "b"), ["localhost"], 1883, "a", "b", name=name)
    assert connection.client._client_id == expected.encode()


def test_only_commands_py_can_publish():
    """Publishing lives in one checked place, and there is no Last Will."""
    publishes = r"publish\w*\s*\(|\.single\(|\.multiple\("
    for path in (REPO / "monitor").rglob("*.py"):
        source = path.read_text()
        assert "will_set" not in source, path
        if path.name == "commands.py":
            assert len(re.findall(r"client\.publish\(", source)) == 1
        else:
            assert not re.search(publishes, source), path


def test_nothing_in_the_monitor_uses_the_sim_channel():
    for path in (REPO / "monitor").rglob("*.*"):
        if path.suffix in (".py", ".js", ".html"):
            assert "morseflow-sim" not in path.read_text(), path


@pytest.mark.skipif(not FIRMWARE.is_dir(), reason="needs the MorseFlow repo")
def test_boards_with_props():
    before = sorted(FIRMWARE.rglob("*"))
    assert populated_boards(FIRMWARE, "prodigy", "cmcm") == [
        "mb-001", "mb-002", "mb-003", "mb-004", "mb-006", "mb-007", "mb-010"
    ]
    assert populated_boards(FIRMWARE, "prodigy", "elsewhere") == []
    assert sorted(FIRMWARE.rglob("*")) == before


def test_a_stub_joins_once_it_has_props(tmp_path):
    configs = tmp_path / "board_configs"
    configs.mkdir()
    (configs / "mb_001.py").write_text('BOARD_ID = "mb-001"\nRFID_INPUT_PORTS = {}\n')
    (configs / "mb_002.py").write_text('BOARD_ID = "mb-002"\nOUTPUT_PORTS = {1: {}}\n')
    assert populated_boards(tmp_path, "prodigy", "cmcm") == ["mb-002"]
