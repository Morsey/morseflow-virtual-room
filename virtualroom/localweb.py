"""The base for the small web servers behind the panel and the monitor.

They refuse requests made by other web pages. They listen only on this machine,
except the monitor when started with --network.
"""

import ipaddress
import json
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def make_local_server(handler, port, network=False):
    server = ThreadingHTTPServer(("0.0.0.0" if network else "127.0.0.1", port), handler)
    server.network = network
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
        host = self.headers.get("Host") or ""
        origin = self.headers.get("Origin")
        if self._is_own_address(host) and origin in (None, "http://" + host):
            return True
        self.send_data(403, {"error": "refused"})
        return False

    def _is_own_address(self, host):
        """Whether ``host`` (name:port) is a way of naming this server."""
        name, _, port = host.rpartition(":")
        if port != str(self.server.server_address[1]):
            return False
        if name in ("127.0.0.1", "localhost"):
            return True
        if not self.server.network:
            return False
        # This machine's own names, or a plain IP address. Any other name
        # could be a web site pointing itself at this machine.
        own = socket.gethostname().lower().split(".")[0]
        if name.lower() in (own, own + ".local"):
            return True
        try:
            ipaddress.IPv4Address(name)
        except ValueError:
            return False
        return True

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
