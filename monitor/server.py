"""The monitor's web server: shows the room and passes on armed commands.

Listens on this machine only, unless started with --network.
"""

import json
import threading
import time
from pathlib import Path

from monitor.commands import NeedsConfirmation, Refused
from monitor.profiles import PROFILES
from virtualroom.localweb import LocalHandler, make_local_server

STATIC = Path(__file__).resolve().parent / "static"
PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/monitor.css": ("monitor.css", "text/css"),
    "/monitor.js": ("monitor.js", "text/javascript"),
    "/commands.js": ("commands.js", "text/javascript"),
    "/icons.js": ("icons.js", "text/javascript"),
    "/tiles.js": ("tiles.js", "text/javascript"),
}
MAX_BODY = 20_000
POSTS = ("/api/arm", "/api/command", "/api/profile")
REFRESH_S = 0.5  # how often an open page is updated


def make_server(monitor, port, network=False):
    server = make_local_server(_Handler, port, network)
    server.monitor = monitor
    return server


class Monitor:
    """The room being watched, which can be changed while running."""

    def __init__(self, model, connect, commander, profile, notice=None):
        """``connect(profile)`` makes a Connection that is not yet started."""
        self.model, self.commander = model, commander
        self.connect = connect
        self.notice = notice  # something the user should know, or None
        # One request at a time, so the room cannot change under a command.
        self._lock = threading.RLock()
        self._use(profile)

    def start(self):
        self.connection.start()

    def stop(self):
        self.connection.stop()

    def switch(self, profile):
        """Watch the other room: disarmed, and with nothing carried over."""
        if not isinstance(profile, str) or profile not in PROFILES:
            raise Refused("unknown room")
        with self._lock:
            if profile == self.profile:
                return
            self.commander.disarm()
            self.connection.stop()  # nothing more arrives after this
            self.model.reset()
            self._use(profile)
            self.start()

    def _use(self, profile):
        self.profile = profile
        self.connection = self.connect(profile)
        self.connection.on_lost = self.commander.disarm
        self.commander.use(self.connection.client, profile)

    def snapshot(self):
        with self._lock:
            return dict(
                self.model.snapshot(),
                profile=self.profile,
                host=self.connection.host,
                error=self.connection.error,
                notice=self.notice,
                armed_seconds=self.commander.armed_seconds(),
            )

    def request(self, path, body):
        """Carry out one POST from the page; returns what to tell it."""
        if path == "/api/profile":
            self.switch(body.get("profile"))
            return {"profile": self.profile}
        confirmed = body.get("confirmed") is True
        with self._lock:
            if path == "/api/command":
                self._check_room(body)
                topic, message = self.commander.send(
                    body.get("board"), body.get("action"), body.get("values"),
                    confirmed,
                )
                return {"sent": topic, "message": message}
            if body.get("armed") is True:
                self._check_room(body)
                self.commander.arm(confirmed)
            else:
                self.commander.disarm()  # disarming never needs anything
            return {"armed_seconds": self.commander.armed_seconds()}

    def _check_room(self, body):
        # Another tab may have switched rooms since this page was last updated.
        if body.get("profile") != self.profile:
            raise Refused("the monitor is now showing the {} room".format(self.profile))


class _Handler(LocalHandler):
    pages, static = PAGES, STATIC

    def do_GET(self):
        if not self.from_own_page() or self.serve_page():
            return
        if self.path == "/api/log":  # the whole event log
            events = list(self.server.monitor.model.events)
            self.send_data(200, {"events": events})
        elif self.path == "/api/events":
            self._stream()
        else:
            self.send_data(404, {"error": "not found"})

    def do_POST(self):
        if not self.from_own_page():
            return
        if self.path not in POSTS:
            self.send_data(404, {"error": "not found"})
            return
        # Other web sites cannot send this type here without permission.
        if self.headers.get("Content-Type") != "application/json":
            self.send_data(415, {"error": "send application/json"})
            return
        try:
            reply = self.server.monitor.request(self.path, self._body())
        except NeedsConfirmation as question:
            self.send_data(409, {"confirm": str(question)})
        except (Refused, ValueError) as exc:
            self.send_data(400, {"error": str(exc)})
        else:
            self.send_data(200, reply)

    def _body(self):
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= MAX_BODY:
            raise ValueError("bad request size")
        body = json.loads(self.rfile.read(length))
        if not isinstance(body, dict):
            raise ValueError("send a JSON object")
        return body

    def _stream(self):
        self.start_stream()
        try:
            while True:
                # Sent regularly even if nothing arrives, as ages keep growing.
                self.send_event(self.server.monitor.snapshot())
                time.sleep(REFRESH_S)
        except OSError:
            pass  # the browser closed the page
