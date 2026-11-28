from concurrent.futures import ThreadPoolExecutor

import pytest

from virtualroom.launcher import __main__ as launcher
from virtualroom.launcher.board_loader import (
    board_config_path,
    board_ids,
    list_boards,
    load_board_config,
)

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


def add_board(firmware_dir, name, board_id):
    path = firmware_dir / "board_configs" / (name + ".py")
    path.write_text("BOARD_ID = {!r}\n".format(board_id))


def test_every_board_config_is_listed_in_order(firmware):
    add_board(firmware, "mb_010", "mb-010")
    add_board(firmware, "mb_002", "mb-002")
    (firmware / "board_configs" / "mb_003.txt").write_text("")
    assert list_boards(firmware) == ["mb_001", "mb_002", "mb_010"]


def test_missing_firmware_folder_lists_nothing(tmp_path):
    assert list_boards(tmp_path / "nowhere") == []


def test_board_ids(firmware):
    add_board(firmware, "mb_002", "mb-002")
    ids = board_ids(firmware, ["mb_001", "mb_002"], 1883)
    assert ids == {"mb_001": "mb-001", "mb_002": "mb-002"}


def test_loading_leaves_no_cache_files(firmware, monkeypatch):
    monkeypatch.setattr("sys.dont_write_bytecode", False)
    load_board_config(firmware, "mb_001", 1883)
    assert not (firmware / "board_configs" / "__pycache__").exists()


@pytest.mark.parametrize(
    "boards, message",
    [
        (["mb_001", "mb_001"], "given twice"),
        (["mb_001", "mb_002"], "more than one board has the ID mb-001"),
        (["mb_001", "mb_999"], "unknown board"),
    ],
)
def test_launcher_starts_nothing_if_any_board_is_bad(
    firmware, monkeypatch, capsys, boards, message
):
    add_board(firmware, "mb_002", "mb-001")  # same ID as mb_001
    root = firmware / "repo"
    (root / "firmware").mkdir(parents=True)
    (root / "firmware" / "morseboard").symlink_to(firmware)
    started = []
    monkeypatch.setattr(launcher, "run_boards", lambda *args: started.append(args))
    assert launcher.main(boards + ["--firmware", str(root)]) == 2
    assert started == []
    assert message in capsys.readouterr().err


def test_launcher_refuses_when_no_boards_are_found(tmp_path, capsys):
    assert launcher.main(["--firmware", str(tmp_path)]) == 2
    assert "no board configs" in capsys.readouterr().err


def test_loading_from_many_threads_leaves_no_cache_files(firmware, monkeypatch):
    # The panel loads configs on several threads at once.
    monkeypatch.setattr("sys.dont_write_bytecode", False)
    for n in range(2, 8):
        add_board(firmware, "mb_00{}".format(n), "mb-00{}".format(n))
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(
            lambda n: load_board_config(firmware, "mb_00{}".format(n % 7 + 1), 1883),
            range(500),
        ))
    assert not list(firmware.rglob("__pycache__"))
    assert not list(firmware.rglob("*.pyc"))
