import socket
import sys

import pytest

from virtualroom.launcher import __main__ as launcher
from virtualroom.launcher import board_process, guard
from virtualroom.launcher.guard import UnsafeBroker, check_broker


def resolve_to(monkeypatch, *addresses):
    """Make name lookups return these addresses, without using the network."""

    def fake(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]

    monkeypatch.setattr(guard.socket, "getaddrinfo", fake)


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1"])
def test_loopback_is_accepted(host):
    check_broker(host, 1883)


@pytest.mark.parametrize(
    "host, address",
    [
        ("cmcm.local", "192.168.10.1"),
        ("cmcm", "100.64.0.1"),  # Tailscale range
        ("localhost", "192.168.10.1"),  # a tampered hosts file
        ("anything", "0.0.0.0"),
    ],
)
def test_other_addresses_are_refused(monkeypatch, host, address):
    resolve_to(monkeypatch, address)
    with pytest.raises(UnsafeBroker):
        check_broker(host, 1883)


def test_one_bad_address_among_good_ones_is_refused(monkeypatch):
    resolve_to(monkeypatch, "127.0.0.1", "192.168.10.1")
    with pytest.raises(UnsafeBroker):
        check_broker("localhost", 1883)


def test_no_addresses_is_refused(monkeypatch):
    resolve_to(monkeypatch)
    with pytest.raises(UnsafeBroker):
        check_broker("localhost", 1883)


def test_failed_lookup_is_refused(monkeypatch):
    def fail(*args, **kwargs):
        raise socket.gaierror("no such name")

    monkeypatch.setattr(guard.socket, "getaddrinfo", fail)
    with pytest.raises(UnsafeBroker):
        check_broker("localhost", 1883)


def test_launcher_starts_nothing_after_a_refusal(monkeypatch, capsys):
    resolve_to(monkeypatch, "192.168.10.1")
    started = []
    monkeypatch.setattr(launcher, "run_boards", lambda *args: started.append(args))
    assert launcher.main(["mb_005"]) == 2
    assert started == []
    assert "refusing to start" in capsys.readouterr().err


def test_launcher_has_no_broker_host_option():
    with pytest.raises(SystemExit):
        launcher.parse_args(["mb_005", "--host", "cmcm.local"])


def test_board_process_refuses_before_loading_firmware(monkeypatch, tmp_path):
    resolve_to(monkeypatch, "192.168.10.1")
    path_before = list(sys.path)
    with pytest.raises(UnsafeBroker):
        board_process.prepare("mb_005", tmp_path, 1883)
    assert sys.path == path_before
