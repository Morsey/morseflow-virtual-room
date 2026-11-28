"""The base for the small web servers behind the panel and the monitor.

They listen only on this machine and refuse requests made by other web pages.
"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def make_local_server(handler, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True  # open event streams must not block exit
    return server


class LocalHandler(BaseHTTPRequestHandler):
    # {path: (file, content type)}, served from ``static``.
    pages = {}
    static = None

    def log_message(self, *args):
        pass  # a line per request would bury anything useful

    def from_own_page(self):
        """Refuse requests aimed at another name, or made by another page.

        Without this, a web site open in the browser could reach this server.
        Replies with the refusal itself and returns False.
        """
        port = self.server.server_address[1]
        hosts = {"{}:{}".format(h, port) for h in ("127.0.0.1", "localhost")}
        origin = self.headers.get("Origin")
        if self.headers.get("Host") in hosts and (
            origin is None or origin in {"http://" + h for h in hosts}
        ):
            return True
        self.send_data(403, {"error": "refused"})
        return False

    def serve_page(self):
        """Serve the requested file, if it is one of the pages."""
        if self.path not in self.pages:
            return False
        name, content_type = self.pages[self.path]
        self.reply(200, (self.static / name).read_bytes(), content_type)
        return True

    def send_data(self, status, data):
        self.reply(status, json.dumps(data).encode(), "application/json")

    def reply(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        # The page may load and contact only this server.
        self.send_header("Content-Security-Policy", "default-src 'self'")
        self.end_headers()
        self.wfile.write(body)

    def start_stream(self):
        """Begin server-sent events; follow with send_event()."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def send_event(self, data=None):
        """Without data, a comment line: it finds out if the browser has gone."""
        line = ": still here" if data is None else "data: " + json.dumps(data)
        self.wfile.write((line + "\n\n").encode())
        self.wfile.flush()
