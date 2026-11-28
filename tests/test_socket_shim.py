import select
import socket
import threading
import time
import types

import pytest

import socket_shim

# Stops a broken test from hanging for ever.
LIMIT_S = 2


@pytest.fixture
def pair():
    """A shim socket connected to an ordinary one, over 127.0.0.1."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        client = socket_shim.socket()
        client.connect(listener.getsockname())
        peer, _ = listener.accept()
    peer.settimeout(LIMIT_S)
    yield client, peer
    client.close()
    peer.close()


def wait_for_data(client):
    assert select.select([client._sock], [], [], LIMIT_S)[0]


def later(action):
    threading.Timer(0.05, action).start()


def test_localhost_resolves_to_ipv4_only():
    addresses = [info[-1] for info in socket_shim.getaddrinfo("localhost", 1883)]
    assert addresses[0] == ("127.0.0.1", 1883)
    assert all(len(address) == 2 for address in addresses)


def test_connects_the_way_the_firmware_does():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        client = socket_shim.socket()
        client.connect(socket_shim.getaddrinfo("localhost", port)[0][-1])
        client.close()


@pytest.mark.parametrize(
    "host", ["192.0.2.1", "192.168.10.1", "100.64.0.1", "0.0.0.0", "cmcm.local"]
)
def test_non_loopback_addresses_are_refused(host, monkeypatch):
    client = socket_shim.socket()
    attempts = []
    # Proves the refusal happens before anything touches the network.
    monkeypatch.setattr(
        client, "_sock", types.SimpleNamespace(connect=attempts.append)
    )
    with pytest.raises(OSError, match="non-loopback"):
        client.connect((host, 1883))
    assert attempts == []


def test_blocking_read_waits_for_all_the_bytes(pair):
    client, peer = pair
    peer.sendall(b"ab")
    later(lambda: peer.sendall(b"cd"))
    assert client.read(4) == b"abcd"


def test_read_leaves_the_rest_for_next_time(pair):
    client, peer = pair
    peer.sendall(b"abcd")
    assert (client.read(1), client.read(3)) == (b"a", b"bcd")


def test_blocking_read_returns_less_if_closed(pair):
    client, peer = pair
    peer.sendall(b"ab")
    peer.close()
    assert client.read(4) == b"ab"
    assert client.read(4) == b""


def test_non_blocking_read_with_nothing_waiting_is_none(pair):
    client, _ = pair
    client.setblocking(False)
    assert client.read(1) is None


def test_non_blocking_read_returns_what_is_there(pair):
    client, peer = pair
    peer.sendall(b"ab")
    wait_for_data(client)
    client.setblocking(False)
    assert client.read(5) == b"ab"


def test_non_blocking_read_of_a_closed_connection_is_empty(pair):
    client, peer = pair
    peer.close()
    wait_for_data(client)
    client.setblocking(False)
    assert client.read(1) == b""


def test_switching_back_to_blocking_waits_again(pair):
    client, peer = pair
    client.setblocking(False)
    client.setblocking(True)
    later(lambda: peer.sendall(b"a"))
    assert client.read(1) == b"a"


@pytest.mark.parametrize("blocking", [True, False])
def test_write_sends_everything_and_keeps_the_mode(pair, blocking):
    client, peer = pair
    client.setblocking(blocking)
    payload = bytes(range(256)) * 20000  # about 5 MB, more than the buffers hold
    received = bytearray()

    def drain():
        time.sleep(0.05)  # let the buffers fill first
        while len(received) < len(payload):
            received.extend(peer.recv(65536))

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    assert client.write(payload) == len(payload)
    reader.join(LIMIT_S)
    assert bytes(received) == payload
    assert client._sock.getblocking() is blocking


def test_install_changes_only_the_given_module():
    real_socket_class = socket.socket
    module = types.SimpleNamespace(socket=socket)
    socket_shim.install(module)
    assert module.socket is socket_shim
    assert socket.socket is real_socket_class
