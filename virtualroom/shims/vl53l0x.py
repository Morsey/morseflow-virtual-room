"""Stand-in for the firmware's VL53L0X driver (spec section 2).

The shims directory must come before the firmware directory on ``sys.path``, so
that this file is imported instead of the real driver.
"""

import machine


class VL53L0X:
    def __init__(self, i2c, address=machine.VL53L0X_ADDRESS, io_timeout_ms=0):
        self._i2c = i2c
        self._address = address
        self.io_timeout_ms = io_timeout_ms  # accepted, but reads never time out
        self._check_present()

    @property
    def range(self):
        """Distance in mm; 65535 means out of range."""
        self._check_present()
        return machine.sim_tof(self._i2c.sda.id).distance_mm

    def _check_present(self):
        # Raising is how the firmware learns of a connect or read failure.
        if self._address not in self._i2c.scan():
            raise OSError("simulated VL53L0X not responding")
