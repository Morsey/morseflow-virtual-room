"""Start the control panel: ``python -m panel`` (virtual room only)."""

import argparse
import signal
import sys
from pathlib import Path

from panel.bridge import LOOPBACK, Bridge
from panel.layouts import load_layouts
from panel.server import Panel, make_server
from virtualroom.launcher.guard import UnsafeBroker, check_broker

DEFAULT_FIRMWARE = Path(__file__).resolve().parents[1].parent / "MorseFlow"
WEB_PORT = 8765


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="python -m panel",
        description="Web control panel for the virtual room.",
    )
    parser.add_argument("--firmware", type=Path, default=DEFAULT_FIRMWARE,
                        help="MorseFlow repo (default: %(default)s)")
    parser.add_argument("--port", type=int, default=1883,
                        help="local broker port (default: %(default)s)")
    parser.add_argument("--web-port", type=int, default=WEB_PORT,
                        help="port for the web page (default: %(default)s)")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    firmware_dir = args.firmware.resolve() / "firmware" / "morseboard"
    load = lambda: load_layouts(firmware_dir, args.port)
    try:
        check_broker(LOOPBACK, args.port)
        load()
        bridge = Bridge(args.port)
        server = make_server(Panel(bridge, load), args.web_port)
    except (UnsafeBroker, ValueError, OSError) as exc:
        print("panel: cannot start: {}".format(exc), file=sys.stderr)
        return 2
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    print("Control panel: http://127.0.0.1:{}".format(args.web_port), flush=True)
    try:
        bridge.start()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        bridge.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
