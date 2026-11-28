"""Reads every board's layout from the firmware's config files (spec 9.1)."""

from virtualroom.launcher.board_loader import (
    load_board_config,
    load_catalogue,
    load_firmware_file,
)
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
    return load_firmware_file(firmware_dir / "pins.py", "pins").PORT_PINS
