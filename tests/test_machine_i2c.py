import pytest

import machine
from machine import I2C, Pin


def make_bus(sda=10):
    return I2C(1, sda=Pin(sda), scl=Pin(sda + 1), freq=10000)


def read_angle(bus):
    return bus.readfrom_mem(0x36, 0x0C, 2)


def test_default_angle_is_zero():
    assert read_angle(make_bus()) == b"\x00\x00"


@pytest.mark.parametrize(
    "degrees, raw",
    [
        (0, 0),
        (90, 1024),
        (180, 2048),
        (359.9, 4095),
        (359.99, 0),  # rounds up to a full turn
        (360, 0),
        (450, 1024),
        (-90, 3072),
    ],
)
def test_angle_is_12_bit_big_endian(degrees, raw):
    machine.sim_set_dial_angle(degrees)
    data = read_angle(make_bus())
    assert len(data) == 2
    # Decoded the same way as the firmware's doorknob.py.
    assert ((data[0] << 8) | data[1]) & 0x0FFF == raw


def test_dial_error_and_recovery():
    bus = make_bus()
    machine.sim_set_dial_error(True)
    with pytest.raises(OSError):
        read_angle(bus)
    machine.sim_set_dial_error(False)
    assert read_angle(bus) == b"\x00\x00"


@pytest.mark.parametrize(
    "addr, memaddr, nbytes",
    [(0x29, 0x0C, 2), (0x36, 0x0E, 2), (0x36, 0x0C, 1)],
)
def test_other_reads_fail(addr, memaddr, nbytes):
    with pytest.raises(OSError):
        make_bus().readfrom_mem(addr, memaddr, nbytes)


def test_scan_lists_tof_only_while_present():
    bus = make_bus(sda=2)
    assert bus.scan() == [0x29]
    machine.sim_set_tof_present(2, False)
    assert bus.scan() == []
    machine.sim_set_tof_present(2, True)
    assert bus.scan() == [0x29]


def test_tof_presence_is_per_sda_pin():
    machine.sim_set_tof_present(2, False)
    assert make_bus(sda=2).scan() == []
    assert make_bus(sda=4).scan() == [0x29]


def test_reset_i2c_restores_defaults():
    machine.sim_set_dial_angle(90)
    machine.sim_set_dial_error(True)
    machine.sim_set_tof_present(2, False)
    machine.reset_i2c()
    assert read_angle(make_bus()) == b"\x00\x00"
    assert make_bus(sda=2).scan() == [0x29]
