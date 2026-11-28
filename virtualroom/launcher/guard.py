"""Broker safety check (spec 2.1).

Virtual boards use the real boards' IDs. One that reached the real broker would
knock the real board offline, so this is checked and not merely assumed.
"""

import ipaddress
import socket

# The only broker virtual boards may use. Deliberately not a command line option.
BROKER_HOST = "localhost"


class UnsafeBroker(Exception):
    pass


def check_broker(host, port):
    """Raise UnsafeBroker unless every address for ``host`` is loopback."""
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UnsafeBroker("cannot resolve broker {}: {}".format(host, exc))
    addresses = {info[4][0] for info in found}
    unsafe = sorted(a for a in addresses if not ipaddress.ip_address(a).is_loopback)
    if unsafe or not addresses:
        raise UnsafeBroker(
            "broker {} is not loopback only: {}".format(host, unsafe or "no address")
        )
