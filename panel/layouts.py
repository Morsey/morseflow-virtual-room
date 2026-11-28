"""Reads every board's layout from the firmware's config files (spec 9.1)."""

import importlib.util
import sys

from virtualroom.launcher.board_loader import load_board_config, load_catalogue
from virtualroom.launcher.layout import board_layout


def load_layouts(firmware_dir, port):
    """{board ID: layout}, read afresh each time. Raises ValueError if unusable."""
    port_pins = _firmware_pins(firmware_dir)
    layouts = {}
    for board_id, (name, site, room) in load_catalogue(firmware_dir, port).items():
        config = load_board_config(firmware_dir, name, port)
        layouts[board_id] = dict(
            board_layout(config, port_pins), id=board_id, site=site, room=room
        )
    return layouts


def _firmware_pins(firmware_dir):
    spec = importlib.util.spec_from_file_location("pins", firmware_dir / "pins.py")
    module = importlib.util.module_from_spec(spec)
    # The firmware repo is read-only: loading must not leave __pycache__ there.
    wrote_bytecode = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = wrote_bytecode
    return module.PORT_PINS
