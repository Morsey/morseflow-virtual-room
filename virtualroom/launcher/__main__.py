"""Start the virtual boards: ``python -m virtualroom.launcher [mb_001 ...]``."""

import argparse
import os
import signal
import sys
from pathlib import Path

from virtualroom.launcher.board_loader import board_ids, load_catalogue
from virtualroom.launcher.control import Control
from virtualroom.launcher.guard import BROKER_HOST, UnsafeBroker, check_broker
from virtualroom.launcher.sim_channel import SimChannel
from virtualroom.launcher.supervisor import Supervisor, say

REPO = Path(__file__).resolve().parents[2]
DEFAULT_FIRMWARE = REPO.parent / "MorseFlow"
RUN_DIR = REPO / "run"  # one working directory per board, ignored by git


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="python -m virtualroom.launcher",
        description="Run virtual Morseboards against the local MQTT broker.",
    )
    parser.add_argument("boards", nargs="*", metavar="board",
                        help="board config names such as mb_005 (default: all)")
    parser.add_argument("--firmware", type=Path, default=DEFAULT_FIRMWARE,
                        help="MorseFlow repo (default: %(default)s)")
    parser.add_argument("--port", type=int, default=1883,
                        help="local broker port (default: %(default)s)")
    return parser.parse_args(argv)


def board_command(board, firmware_dir, port):
    return [
        sys.executable, "-B", "-m", "virtualroom.launcher.board_process",
        board, "--firmware", str(firmware_dir), "--port", str(port),
    ]


def board_specs(catalogue, firmware_dir, port):
    """How to run each board: {board ID: (command, working directory)}."""
    specs = {}
    for board_id, (name, _site, _room) in catalogue.items():
        work_dir = RUN_DIR / name.replace("_", "-")
        specs[board_id] = (board_command(name, firmware_dir, port), work_dir)
    return specs


def load_boards(firmware_dir, port, catalogue=None):
    """(specs, rooms) for every board, re-reading the configs unless given."""
    catalogue = catalogue or load_catalogue(firmware_dir, port)
    rooms = {board: (site, room) for board, (_, site, room) in catalogue.items()}
    return board_specs(catalogue, firmware_dir, port), rooms


def main(argv=None):
    args = parse_args(argv)
    firmware_dir = args.firmware.resolve() / "firmware" / "morseboard"
    # Everything is checked before the first board starts.
    try:
        check_broker(BROKER_HOST, args.port)
        chosen = board_ids(firmware_dir, args.boards, args.port)
        catalogue = load_catalogue(firmware_dir, args.port)
    except (UnsafeBroker, ValueError) as exc:
        print("[launcher] refusing to start: {}".format(exc), file=sys.stderr)
        return 2
    # With no names, every board is started.
    labels = list(chosen.values()) if args.boards else list(catalogue)
    return run_boards(catalogue, labels, firmware_dir, args.port)


def run_boards(catalogue, labels, firmware_dir, port):
    """Run until Ctrl-C. Any board in the catalogue can be started meanwhile."""
    # PYTHONUNBUFFERED shows each board's log as it happens.
    env = dict(os.environ, PYTHONPATH=str(REPO), PYTHONUNBUFFERED="1")
    # Treat "kill" like Ctrl-C, so boards are not left running on their own.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    specs, rooms = load_boards(firmware_dir, port, catalogue)
    channel = SimChannel(rooms, port)
    supervisor = Supervisor(specs, env, channel)
    reload = lambda: load_boards(firmware_dir, port)
    control = Control(supervisor, channel, reload)
    channel.on_command = control.handle
    channel.on_offline = control.handle_offline
    say("launcher", "starting {} board(s) on {}:{}".format(
        len(labels), BROKER_HOST, port))
    try:
        channel.start()
        return supervisor.run(labels)
    finally:
        channel.stop()


if __name__ == "__main__":
    sys.exit(main())
