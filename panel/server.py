"""The web server behind the control panel (spec 9.1).

Listens only on this Mac. It serves the page, streams the room's state to it,
and publishes the commands it sends - but only to the sim control channel, plus
one deliberately bad message to test a board.
"""

import json
import queue
import re
from pathlib import Path

from virtualroom.localweb import LocalHandler, make_local_server

STATIC = Path(__file__).resolve().parent / "static"
PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/panel.css": ("panel.css", "text/css"),
    "/panel.js": ("panel.js", "text/javascript"),
    "/outputs.js": ("outputs.js", "text/javascript"),
    "/firings.js": ("firings.js", "text/javascript"),
}
_NAME = r"[^/+#]+"
# Every topic the page may publish to. Nothing under morseflow/ is allowed.
ALLOWED_TOPIC = re.compile(
    r"morseflow-sim/(?P<site>{n})/(?P<room>{n})/(?:_launcher/cmd|(?P<board>{n})/"
    r"(?:in/(?:rfid|switch|candle|tof|book)/\d+|in/dial|"
    r"fault/(?:offline|network|dial)|fault/(?:tof|stuck)/\d+))".format(n=_NAME)
)
MALFORMED_PAYLOAD = "this is not JSON"
MAX_BODY = 10_000
KEEPALIVE_S = 15


class Rejected(Exception):
    pass


class Panel:
    def __init__(self, bridge, load_layouts):
        self.bridge = bridge
        self.load_layouts = load_layouts  # read afresh, so reloads show up

    def send(self, topic, payload):
        match = ALLOWED_TOPIC.fullmatch(topic) if isinstance(topic, str) else None
        if not match or not isinstance(payload, dict):
            raise Rejected("not a command the panel may send")
        self._check_target(match["site"], match["room"], match["board"])
        self._publish(topic, json.dumps(payload))

    def malformed(self, board):
        """Bad JSON to a board's own command topic (spec 4.4 and 9.2)."""
        layout = self.load_layouts().get(board)
        if not layout:
            raise Rejected("no such board")
        topic = "morseflow/{site}/{room}/{id}/cmd/relay".format(**layout)
        self._publish(topic, MALFORMED_PAYLOAD)

    def _check_target(self, site, room, board):
        rooms = {
            (b["id"], b["site"], b["room"]) for b in self.load_layouts().values()
        }
        known = (
            (board, site, room) in rooms
            if board else any((site, room) == entry[1:] for entry in rooms)
        )
        if not known:
            raise Rejected("no such board or room")

    def _publish(self, topic, payload):
        if not self.bridge.publish(topic, payload):
            raise Rejected("the panel is not connected to the broker")


def make_server(panel, port):
    server = make_local_server(_Handler, port)
    server.panel = panel
    return server


class _Handler(LocalHandler):
    pages, static = PAGES, STATIC

    def do_GET(self):
        if not self.from_own_page() or self.serve_page():
            return
        if self.path == "/api/layout":
            try:
                boards = list(self.server.panel.load_layouts().values())
            except ValueError as exc:
                self.send_data(500, {"error": str(exc)})
            else:
                self.send_data(200, {"boards": boards})
        elif self.path == "/api/events":
            self._stream()
        else:
            self.send_data(404, {"error": "not found"})

    def do_POST(self):
        if not self.from_own_page():
            return
        # Other web sites cannot send this type here without permission.
        if self.headers.get("Content-Type") != "application/json":
            self.send_data(415, {"error": "send application/json"})
            return
        try:
            body = self._body()
            if self.path == "/api/send":
                self.server.panel.send(body.get("topic"), body.get("payload"))
            elif self.path == "/api/malformed":
                self.server.panel.malformed(body.get("board"))
            elif self.path == "/api/clear_firings":
                self.server.panel.bridge.clear_firings()
            else:
                self.send_data(404, {"error": "not found"})
                return
        except (Rejected, ValueError) as exc:
            self.send_data(400, {"error": str(exc)})
        else:
            self.send_data(200, {"ok": True})

    def _body(self):
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= MAX_BODY:
            raise ValueError("bad request size")
        body = json.loads(self.rfile.read(length))
        if not isinstance(body, dict):
            raise ValueError("send a JSON object")
        return body

    def _stream(self):
        """Server-sent events: the room's state, every time it changes."""
        self.start_stream()
        bridge = self.server.panel.bridge
        updates = bridge.listen()
        try:
            while True:
                try:
                    self.send_event(updates.get(timeout=KEEPALIVE_S))
                except queue.Empty:
                    self.send_event()
        except OSError:
            pass  # the browser closed the page
        finally:
            bridge.stop_listening(updates)
