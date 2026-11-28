"""Start the virtual boards: ``python -m virtualroom.launcher [mb_001 ...]``."""

import argparse
import os
import signal
import sys
from pathlib import Path

from virtualroom.launcher.board_loader import board_ids, board_roots, list_boards
from virtualroom.launcher.guard import BROKER_HOST, UnsafeBroker, check_broker
from virtualroom.launcher.sim_channel import SimChannel
from virtualroom.launcher.supervisor import say, supervise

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


def main(argv=None):
    args = parse_args(argv)
    firmware_dir = args.firmware.resolve() / "firmware" / "morseboard"
    # Everything is checked before the first board starts.
    try:
        check_broker(BROKER_HOST, args.port)
        names = args.boards or list_boards(firmware_dir)
        if not names:
            raise ValueError("no board configs found in {}".format(firmware_dir))
        ids = board_ids(firmware_dir, names, args.port)
    except (UnsafeBroker, ValueError) as exc:
        print("[launcher] refusing to start: {}".format(exc), file=sys.stderr)
        return 2

    boards = []
    for name, board_id in ids.items():
        # The firmware writes files here, such as doorknob_config.json.
        work_dir = RUN_DIR / name.replace("_", "-")
        work_dir.mkdir(parents=True, exist_ok=True)
        command = board_command(name, firmware_dir, args.port)
        boards.append((board_id, command, work_dir))

    # PYTHONUNBUFFERED shows each board's log as it happens.
    env = dict(os.environ, PYTHONPATH=str(REPO), PYTHONUNBUFFERED="1")
    # Treat "kill" like Ctrl-C, so boards are not left running on their own.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    say("launcher", "starting {} board(s) on {}:{}".format(
        len(boards), BROKER_HOST, args.port))
    channel = SimChannel(board_roots(firmware_dir, ids, args.port), args.port)
    try:
        channel.start()
        return supervise(boards, env, channel.links)
    finally:
        channel.stop()


if __name__ == "__main__":
    sys.exit(main())
