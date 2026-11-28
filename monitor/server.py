"""The monitor's web server. It only shows things: there is nothing to send to.

Listens on this Mac only.
"""

import time
from pathlib import Path

from virtualroom.localweb import LocalHandler, make_local_server

STATIC = Path(__file__).resolve().parent / "static"
PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/monitor.css": ("monitor.css", "text/css"),
    "/monitor.js": ("monitor.js", "text/javascript"),
}
REFRESH_S = 0.5  # how often an open page is updated


def make_server(monitor, port):
    server = make_local_server(_Handler, port)
    server.monitor = monitor
    return server


class Monitor:
    def __init__(self, model, connection, profile, notice=None):
        self.model, self.connection = model, connection
        self.profile = profile
        self.notice = notice  # something the user should know, or None

    def snapshot(self):
        return dict(
            self.model.snapshot(),
            profile=self.profile,
            host=self.connection.host,
            error=self.connection.error,
            notice=self.notice,
        )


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

    def _stream(self):
        self.start_stream()
        try:
            while True:
                # Sent regularly even if nothing arrives, as ages keep growing.
                self.send_event(self.server.monitor.snapshot())
                time.sleep(REFRESH_S)
        except OSError:
            pass  # the browser closed the page
