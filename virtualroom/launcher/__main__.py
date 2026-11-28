"""Start one virtual board: ``python -m virtualroom.launcher mb_005``."""

import argparse
import os
import signal
import subprocess
import sys
from pathlib import Path

from virtualroom.launcher.board_loader import board_config_path
from virtualroom.launcher.guard import BROKER_HOST, UnsafeBroker, check_broker

REPO = Path(__file__).resolve().parents[2]
DEFAULT_FIRMWARE = REPO.parent / "MorseFlow"
RUN_DIR = REPO / "run"  # one working directory per board, ignored by git
# How long a board gets to stop before it is stopped more firmly.
STOP_TIMEOUT_S = 2


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="python -m virtualroom.launcher",
        description="Run one virtual Morseboard against the local MQTT broker.",
    )
    parser.add_argument("board", help="board config name, for example mb_005")
    parser.add_argument("--firmware", type=Path, default=DEFAULT_FIRMWARE,
                        help="MorseFlow repo (default: %(default)s)")
    parser.add_argument("--port", type=int, default=1883,
                        help="local broker port (default: %(default)s)")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    firmware_dir = args.firmware.resolve() / "firmware" / "morseboard"
    try:
        check_broker(BROKER_HOST, args.port)
        board_config_path(firmware_dir, args.board)
    except (UnsafeBroker, ValueError) as exc:
        print("[launcher] refusing to start: {}".format(exc), file=sys.stderr)
        return 2

    # The firmware writes files here, such as doorknob_config.json.
    work_dir = RUN_DIR / args.board.replace("_", "-")
    work_dir.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable, "-B", "-m", "virtualroom.launcher.board_process",
        args.board, "--firmware", str(firmware_dir), "--port", str(args.port),
    ]
    # PYTHONUNBUFFERED shows the board's log as it happens, even through a pipe.
    env = dict(os.environ, PYTHONPATH=str(REPO), PYTHONUNBUFFERED="1")
    print("[launcher] starting {} on {}:{}".format(args.board, BROKER_HOST, args.port),
          flush=True)
    return run_board(command, work_dir, env)


def run_board(command, work_dir, env):
    """Run the board process until it ends or the launcher is told to stop."""
    # Treat "kill" like Ctrl-C, so the board is not left running on its own.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    board = subprocess.Popen(command, cwd=work_dir, env=env)
    try:
        return board.wait()
    except KeyboardInterrupt:
        stop_board(board)
        return 0


def stop_board(board):
    try:
        # Ctrl-C in a terminal reaches the board too, so give it a moment first.
        board.wait(timeout=0.5)
        return
    except subprocess.TimeoutExpired:
        board.send_signal(signal.SIGINT)
    try:
        board.wait(timeout=STOP_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        board.kill()
        board.wait()


if __name__ == "__main__":
    sys.exit(main())
