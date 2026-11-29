"""Start and stop the virtual room: ``./room start``, ``stop`` or ``status``."""

import argparse
import sys
from pathlib import Path

from roomctl.parts import Failed, Part, Room, listening

REPO = Path(__file__).resolve().parent.parent
BROKER_PORT = 1883
# In starting order; stopped in reverse.
PARTS = (
    Part("boards", "Virtual boards", ["-m", "virtualroom.launcher"],
         needs_broker=True, signature=("-m", "virtualroom.launcher")),
    Part("monitor", "Room monitor", ["-m", "monitor"], port=8766,
         signature=("-m", "monitor")),
    Part("panel", "Control panel", ["-m", "panel"], port=8765,
         needs_broker=True, signature=("-m", "panel")),
)


def make_room():
    return Room(PARTS, REPO / "run" / "room", sys.executable, REPO)


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="./room", description="Start and stop the virtual room."
    )
    parser.add_argument("action", choices=["start", "stop", "status"])
    parser.add_argument("parts", nargs="*", metavar="part",
                        help="boards, monitor or panel (default: all)")
    args = parser.parse_args(argv)
    unknown = [p for p in args.parts if p not in [part.name for part in PARTS]]
    if unknown:
        parser.error("unknown part: {}".format(", ".join(unknown)))
    return args


def start(room, names):
    needs_broker = any(room.parts[n].needs_broker for n in names)
    if needs_broker and not listening(BROKER_PORT):
        print("Mosquitto is not running on this Mac. Start it with:\n"
              "    brew services start mosquitto")
        return 1
    failed = False
    for name in names:
        part = room.parts[name]
        if room.running(name):
            print("{:15} already running  {}".format(part.title, part.address or ""))
            continue
        try:
            room.start(name)
        except Failed as exc:
            failed = True
            print("{:15} NOT STARTED: {}".format(part.title, exc))
        else:
            print("{:15} started  {}".format(part.title, part.address or ""))
    return 1 if failed else 0


def stop(room, names):
    for name in reversed(names):
        part = room.parts[name]
        if room.stop(name):
            print("{:15} stopped".format(part.title))
            continue
        others = room.started_elsewhere(name)
        note = ("running, but not started by ./room (process {}): left alone"
                .format(", ".join(map(str, others))) if others else "was not running")
        print("{:15} {}".format(part.title, note))
    return 0


def status(room, names):
    print("{:15} {}".format("Mosquitto", "running" if listening(BROKER_PORT)
                            else "NOT running"))
    for name in names:
        part = room.parts[name]
        pid = room.running(name)
        if pid:
            where = "{}  ".format(part.address) if part.address else ""
            text = "running  {}log: {}".format(
                where, room.log_path(name).relative_to(room.cwd))
        else:
            others = room.started_elsewhere(name)
            if others:
                text = "running, not started by ./room (process {})".format(
                    ", ".join(map(str, others)))
            elif part.port and listening(part.port):
                text = "stopped, but something else is using port {}".format(part.port)
            else:
                text = "stopped"
        print("{:15} {}".format(part.title, text))
    return 0


def main(argv=None, room=None):
    args = parse_args(argv)
    room = room or make_room()
    # Always in the standard order, whatever order they were typed in.
    names = [n for n in room.parts if not args.parts or n in args.parts]
    actions = {"start": start, "stop": stop, "status": status}
    return actions[args.action](room, names)


if __name__ == "__main__":
    sys.exit(main())
