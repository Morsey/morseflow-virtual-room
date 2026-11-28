"""Builds the ``board_config`` module that a virtual board runs with (spec 2)."""

import importlib.util
import re

from virtualroom.launcher.guard import BROKER_HOST


def board_config_path(firmware_dir, board):
    """Path of a board's config file, such as board_configs/mb_005.py."""
    path = firmware_dir / "board_configs" / "{}.py".format(board)
    # The pattern rejects template.py and anything that is not a board name.
    if not re.fullmatch(r"mb_\d{3}", board) or not path.is_file():
        raise ValueError("unknown board {!r} (looked for {})".format(board, path))
    return path


def load_board_config(firmware_dir, board, port):
    """Load the config, with the broker settings forced to the local broker.

    The firmware reads this module in place of its own board_config.py.
    """
    path = board_config_path(firmware_dir, board)
    spec = importlib.util.spec_from_file_location("board_config", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Applied after loading, so nothing in the board's file can override them.
    module.MQTT_HOST = BROKER_HOST
    module.MQTT_PORT = port
    module.MQTT_USERNAME = None
    module.MQTT_PASSWORD = None
    return module
