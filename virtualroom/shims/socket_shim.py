"""MicroPython-style sockets for the firmware's MQTT client (spec section 2).

This file cannot be called socket.py: Python's own ``socket`` module is needed
here and elsewhere. Call ``install(mqtt_client)`` to give it to that one module.

Uncertain: how reads behave beyond "return None when no data is waiting" is how
MicroPython streams are understood to work; it is not checked on a real board.
"""

import ipaddress
import socket as _socket
import sys
import time
import weakref


# Simulator only: the network fault (spec 9.3).
_sockets = weakref.WeakSet()  # every socket still in existence
_cut_until = 0.0


def sim_cut_network(seconds):
    """Drop every connection, and refuse new ones for this long."""
    global _cut_until
    _cut_until = time.monotonic() + seconds
    for sock in list(_sockets):
        sock._sever()


def sim_restore_network():
    global _cut_until
    _cut_until = 0.0


def getaddrinfo(host, port):
    # IPv4 only, as the firmware's socket() is. On a Mac "localhost" otherwise
    # gives the IPv6 address first.
    return _socket.getaddrinfo(host, port, _socket.AF_INET, _socket.SOCK_STREAM)


class socket:
    def __init__(self):
        self._sock = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        self._blocking = True
        _sockets.add(self)

    def connect(self, address):
        _require_loopback(address[0])
        if time.monotonic() < _cut_until:
            raise OSError("simulated network fault")
        self._sock.connect(address)

    def setblocking(self, flag):
        self._blocking = bool(flag)
        self._sock.setblocking(self._blocking)

    def read(self, n):
        """Blocking: ``n`` bytes, or fewer if the connection closes.

        Non-blocking: whatever is waiting, up to ``n`` bytes, or None.
        """
        data = bytearray()
        while len(data) < n:
            try:
                chunk = self._sock.recv(n - len(data))
            except BlockingIOError:  # nothing more waiting (non-blocking only)
                return bytes(data) if data else None
            if not chunk:  # the other end closed the connection
                break
            data.extend(chunk)
        return bytes(data)

    def write(self, data):
        # The firmware ignores the result, so a partial send would silently
        # corrupt the stream. Always send everything, then restore the mode.
        self._sock.setblocking(True)
        try:
            self._sock.sendall(data)
        finally:
            self._sock.setblocking(self._blocking)
        return len(data)

    def close(self):
        self._sock.close()

    def _sever(self):
        # Shutting down, not closing, lets the firmware find out for itself:
        # its next read is empty and its next write fails.
        try:
            self._sock.shutdown(_socket.SHUT_RDWR)
        except OSError:
            pass  # never connected, or already closed


def _require_loopback(host):
    """Second guard against reaching the real broker (spec 2.1).

    Virtual boards use the real boards' IDs. This is in addition to the
    launcher's check, not a replacement for it.
    """
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:  # not an IP address, so it cannot be verified
        loopback = False
    if not loopback:
        raise OSError("virtual board refused non-loopback address {}".format(host))


def install(mqtt_client):
    """Make the firmware's mqtt_client module use these sockets."""
    mqtt_client.socket = sys.modules[__name__]
