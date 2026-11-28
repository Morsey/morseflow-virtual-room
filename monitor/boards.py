"""The boards the monitor always lists: those with props in the firmware.

Read from the firmware's configs, so a stub board appears once it has props.
The local copy of the firmware may differ from what the real boards run.
"""

from virtualroom.launcher.board_loader import load_board_config, load_catalogue
from virtualroom.launcher.layout import PORT_TYPES

PORT_SETTINGS = [name for name, _kind in PORT_TYPES] + ["OUTPUT_PORTS"]
FITTINGS = ("BOOKSHELF_MATRIX", "DOORKNOB_PUZZLE")


def populated_boards(firmware_dir, site, room):
    """IDs of this room's boards that have at least one prop.

    Raises ValueError if the configs cannot be read.
    """
    found = []
    # The broker port only fills in a setting the monitor does not use.
    for board_id, (name, *where) in load_catalogue(firmware_dir, 1883).items():
        if where != [site, room]:
            continue
        config = load_board_config(firmware_dir, name, 1883)
        if any(getattr(config, n, None) for n in (*PORT_SETTINGS, *FITTINGS)):
            found.append(board_id)
    return sorted(found)
