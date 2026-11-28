import sys
from pathlib import Path

import pytest

# The shims are imported by bare name ("import machine"), as the firmware does.
SHIMS = Path(__file__).resolve().parent.parent / "virtualroom" / "shims"
sys.path.insert(0, str(SHIMS))

import machine  # noqa: E402  (needs the path set above)
import neopixel  # noqa: E402
import sim_uart  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_hardware():
    machine.reset_pins()
    machine.reset_i2c()
    sim_uart.reset_uart()
    neopixel.reset_pixels()
