"""Start the room monitor: ``python -m monitor [--profile real]``."""

import argparse
import re
import signal
import socket
import sys
from pathlib import Path

from monitor.boards import populated_boards
from monitor.commands import Commander
from monitor.connection import Connection
from monitor.model import Model
from monitor.profiles import PROFILES, credentials
from monitor.server import Monitor, make_server

DEFAULT_FIRMWARE = Path(__file__).resolve().parents[1].parent / "MorseFlow"
WEB_PORT = 8766


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="python -m monitor",
        description="Watch a room, virtual or real, and send it output commands.",
    )
    parser.add_argument("--profile", choices=sorted(PROFILES), default="virtual",
                        help="room to start with; the page can switch")
    parser.add_argument("--port", type=int, default=1883,
                        help="broker port (default: %(default)s)")
    parser.add_argument("--web-port", type=int, default=WEB_PORT,
                        help="port for the web page (default: %(default)s)")
    parser.add_argument("--network", action="store_true",
                        help="let other devices on the network open the page; "
                             "there is no password")
    parser.add_argument("--site", type=_topic_part, default="prodigy")
    parser.add_argument("--room", type=_topic_part, default="cmcm")
    parser.add_argument("--name", type=_topic_part,
                        help="tells a second monitor apart from the first")
    parser.add_argument("--firmware", type=Path, default=DEFAULT_FIRMWARE,
                        help="MorseFlow repo, to list boards (default: %(default)s)")
    return parser.parse_args(argv)


def _topic_part(text):
    # Wildcards or slashes would widen what is subscribed to.
    if not re.fullmatch(r"[A-Za-z0-9_-]+", text):
        raise argparse.ArgumentTypeError("use letters, numbers, - and _ only")
    return text


def expected_boards(args):
    """(board IDs to list, notice if they could not be read)."""
    firmware_dir = args.firmware.resolve() / "firmware" / "morseboard"
    try:
        return populated_boards(firmware_dir, args.site, args.room), None
    except ValueError as exc:
        return [], "Showing only boards heard from: {}".format(exc)


def connection_maker(args, model):
    """A function making the (unstarted) connection for a profile."""

    def connect(profile):
        # The login is for the real broker, and is not offered to any other.
        login = credentials() if profile == "real" else (None, None)
        return Connection(
            model, PROFILES[profile], args.port, args.site, args.room,
            name=args.name, login=login,
        )

    return connect


def main(argv=None):
    args = parse_args(argv)
    boards, notice = expected_boards(args)
    model = Model(args.site, args.room, boards)
    connect = connection_maker(args, model)
    # Monitor gives the commander its connection.
    commander = Commander(model, None, args.profile, args.site, args.room)
    monitor = Monitor(model, connect, commander, args.profile, notice)
    try:
        server = make_server(monitor, args.web_port, args.network)
    except OSError as exc:
        print("monitor: cannot start: {}".format(exc), file=sys.stderr)
        return 2
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    if notice:
        print(notice)
    print("Room monitor ({} room): http://127.0.0.1:{}".format(
        args.profile, args.web_port), flush=True)
    if args.network:
        print("Open to the network, with no password: http://{}.local:{}".format(
            socket.gethostname().split(".")[0], args.web_port), flush=True)
    try:
        monitor.start()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        monitor.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
