"""The web server behind the control panel (spec 9.1).

Listens only on this Mac. It serves the page, streams the room's state to it,
and publishes the commands it sends - but only to the sim control channel, plus
one deliberately bad message to test a board.
"""

import json
import queue
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

STATIC = Path(__file__).resolve().parent / "static"
PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/panel.css": ("panel.css", "text/css"),
    "/panel.js": ("panel.js", "text/javascript"),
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
    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    server.daemon_threads = True  # open event streams must not block exit
    server.panel = panel
    return server


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if not self._from_this_panel():
            return
        if self.path in PAGES:
            name, content_type = PAGES[self.path]
            self._reply(200, (STATIC / name).read_bytes(), content_type)
        elif self.path == "/api/layout":
            try:
                boards = list(self.server.panel.load_layouts().values())
            except ValueError as exc:
                self._json(500, {"error": str(exc)})
            else:
                self._json(200, {"boards": boards})
        elif self.path == "/api/events":
            self._stream()
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if not self._from_this_panel():
            return
        # Other web sites cannot send this type here without permission.
        if self.headers.get("Content-Type") != "application/json":
            self._json(415, {"error": "send application/json"})
            return
        try:
            body = self._body()
            if self.path == "/api/send":
                self.server.panel.send(body.get("topic"), body.get("payload"))
            elif self.path == "/api/malformed":
                self.server.panel.malformed(body.get("board"))
            else:
                self._json(404, {"error": "not found"})
                return
        except (Rejected, ValueError) as exc:
            self._json(400, {"error": str(exc)})
        else:
            self._json(200, {"ok": True})

    def log_message(self, *args):
        pass  # a line per request would bury anything useful

    def _from_this_panel(self):
        """Refuse requests aimed at another name, or made by another page.

        Without this, a web site open in the browser could control the room.
        """
        port = self.server.server_address[1]
        hosts = {"{}:{}".format(h, port) for h in ("127.0.0.1", "localhost")}
        origin = self.headers.get("Origin")
        if self.headers.get("Host") in hosts and (
            origin is None or origin in {"http://" + h for h in hosts}
        ):
            return True
        self._json(403, {"error": "refused"})
        return False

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
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        bridge = self.server.panel.bridge
        updates = bridge.listen()
        try:
            while True:
                try:
                    line = "data: {}\n\n".format(
                        json.dumps(updates.get(timeout=KEEPALIVE_S))
                    )
                except queue.Empty:
                    line = ": still here\n\n"  # finds out if the browser has gone
                self.wfile.write(line.encode())
                self.wfile.flush()
        except OSError:
            pass  # the browser closed the page
        finally:
            bridge.stop_listening(updates)

    def _json(self, status, data):
        self._reply(status, json.dumps(data).encode(), "application/json")

    def _reply(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        # The page may load and contact only this server.
        self.send_header("Content-Security-Policy", "default-src 'self'")
        self.end_headers()
        self.wfile.write(body)
