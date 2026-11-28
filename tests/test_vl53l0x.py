from pathlib import Path

import pytest

import machine
import vl53l0x
from machine import I2C, Pin


def make_sensor(sda=2):
    bus = I2C(1, sda=Pin(sda), scl=Pin(sda + 1), freq=100000)
    # Called the same way as the firmware's ToFPort.
    return vl53l0x.VL53L0X(bus, address=0x29, io_timeout_ms=500)


def test_the_shim_is_the_module_imported():
    assert Path(vl53l0x.__file__).parent.name == "shims"


def test_default_distance():
    assert make_sensor().range == 1000


@pytest.mark.parametrize("distance_mm", [0, 245, 65535])
def test_range_follows_the_simulated_distance(distance_mm):
    sensor = make_sensor()
    machine.sim_set_tof_distance(2, distance_mm)
    assert sensor.range == distance_mm


@pytest.mark.parametrize("distance_mm", [-1, 65536])
def test_invalid_distance_is_rejected(distance_mm):
    with pytest.raises(ValueError):
        machine.sim_set_tof_distance(2, distance_mm)


def test_missing_sensor_cannot_connect():
    machine.sim_set_tof_present(2, False)
    with pytest.raises(OSError):
        make_sensor()


def test_sensor_lost_in_use_then_recovered():
    sensor = make_sensor()
    machine.sim_set_tof_present(2, False)
    with pytest.raises(OSError):
        sensor.range
    machine.sim_set_tof_present(2, True)
    assert sensor.range == 1000


def test_wrong_address_is_rejected():
    bus = I2C(1, sda=Pin(2), scl=Pin(3))
    with pytest.raises(OSError):
        vl53l0x.VL53L0X(bus, address=0x30)


def test_two_sensors_read_separately():
    first, second = make_sensor(sda=2), make_sensor(sda=4)
    machine.sim_set_tof_distance(2, 100)
    machine.sim_set_tof_distance(4, 200)
    assert (first.range, second.range) == (100, 200)
