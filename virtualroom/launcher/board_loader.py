"""Finds board configs and builds the ``board_config`` module (spec 2)."""

import importlib.util
import re
import sys

from virtualroom.launcher.guard import BROKER_HOST

# Matches real board configs and rejects template.py and anything else.
BOARD_NAME = re.compile(r"mb_\d{3}")


def list_boards(firmware_dir):
    """Names of every board config, read from the files each time (spec 8)."""
    paths = (firmware_dir / "board_configs").glob("*.py")
    return sorted(p.stem for p in paths if BOARD_NAME.fullmatch(p.stem))


def board_config_path(firmware_dir, board):
    """Path of a board's config file, such as board_configs/mb_005.py."""
    path = firmware_dir / "board_configs" / "{}.py".format(board)
    if not BOARD_NAME.fullmatch(board) or not path.is_file():
        raise ValueError("unknown board {!r} (looked for {})".format(board, path))
    return path


def load_board_config(firmware_dir, board, port):
    """Load the config, with the broker settings forced to the local broker.

    The firmware reads this module in place of its own board_config.py.
    """
    path = board_config_path(firmware_dir, board)
    spec = importlib.util.spec_from_file_location("board_config", path)
    module = importlib.util.module_from_spec(spec)
    # The firmware repo is read-only: loading must not leave __pycache__ there.
    wrote_bytecode = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = wrote_bytecode
    # Applied after loading, so nothing in the board's file can override them.
    module.MQTT_HOST = BROKER_HOST
    module.MQTT_PORT = port
    module.MQTT_USERNAME = None
    module.MQTT_PASSWORD = None
    return module


def board_ids(firmware_dir, boards, port):
    """Map each board name to its ID, refusing any two that share one.

    The ID is the MQTT client ID, so two boards with the same ID would keep
    disconnecting each other.
    """
    ids = {}
    for board in boards:
        if board in ids:
            raise ValueError("board {} was given twice".format(board))
        config = load_board_config(firmware_dir, board, port)
        # The firmware's own default, for a config that does not set one.
        board_id = getattr(config, "BOARD_ID", "mb-unconfigured")
        if board_id in ids.values():
            raise ValueError("more than one board has the ID {}".format(board_id))
        ids[board] = board_id
    return ids


def board_roots(firmware_dir, ids, port):
    """Map each board ID to its (site, room), which are part of its topics."""
    roots = {}
    for board, board_id in ids.items():
        config = load_board_config(firmware_dir, board, port)
        # The firmware's own defaults, for configs that do not set them.
        site = getattr(config, "SITE", "prodigy")
        roots[board_id] = (site, getattr(config, "ROOM", "cmcm"))
    return roots
