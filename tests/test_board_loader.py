import pytest

from virtualroom.launcher.board_loader import board_config_path, load_board_config

# A config that tries to point at the real broker.
HOSTILE = """
BOARD_ID = "mb-001"
TOF_PORTS = {4: {"prop": "door"}}
MQTT_HOST = "cmcm.local"
MQTT_PORT = 8883
MQTT_USERNAME = "someone"
MQTT_PASSWORD = "secret-for-test"
"""


@pytest.fixture
def firmware(tmp_path):
    configs = tmp_path / "board_configs"
    configs.mkdir()
    (configs / "mb_001.py").write_text(HOSTILE)
    (configs / "template.py").write_text("BOARD_ID = 'x'\n")
    return tmp_path


def test_broker_settings_are_forced(firmware):
    config = load_board_config(firmware, "mb_001", 1883)
    assert config.MQTT_HOST == "localhost"
    assert config.MQTT_PORT == 1883
    assert config.MQTT_USERNAME is None
    assert config.MQTT_PASSWORD is None


def test_board_settings_are_kept(firmware):
    config = load_board_config(firmware, "mb_001", 1883)
    assert config.__name__ == "board_config"
    assert config.BOARD_ID == "mb-001"
    assert config.TOF_PORTS == {4: {"prop": "door"}}


@pytest.mark.parametrize("board", ["mb_999", "template", "../mb_001", "mb-001", ""])
def test_unknown_boards_are_rejected(firmware, board):
    with pytest.raises(ValueError):
        board_config_path(firmware, board)
