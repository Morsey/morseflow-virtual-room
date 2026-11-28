"""Faults inside a board (spec 9.2 and 9.3): network, sensors and stuck pins.

Import this only inside a board process, where the fakes are available.
Crash and power faults act on the whole process, so the launcher handles those.
"""

import threading

import machine
import socket_shim
from machine import Pin

DEFAULT_NETWORK_FAULT_MS = 10000
MAX_NETWORK_FAULT_MS = 3_600_000  # an hour


class BoardFaults:
    def __init__(self, inputs):
        self.inputs = inputs
        self.active = {}  # shown under "faults" in view/inputs
        # Called when a fault ends by itself, so the view can be republished.
        self.on_change = lambda: None
        self._network_timer = None

    def set_network(self, enabled, duration_ms=DEFAULT_NETWORK_FAULT_MS):
        """Cut the connection for a while. The firmware then reconnects."""
        if enabled and not 0 < duration_ms <= MAX_NETWORK_FAULT_MS:
            raise ValueError("duration_ms must be 1 to {}".format(MAX_NETWORK_FAULT_MS))
        if self._network_timer:
            self._network_timer.cancel()
            self._network_timer = None
        if not enabled:
            socket_shim.sim_restore_network()
            self.active.pop("network", None)
            return
        socket_shim.sim_cut_network(duration_ms / 1000)
        self.active["network"] = True
        self._network_timer = threading.Timer(duration_ms / 1000, self._network_back)
        self._network_timer.daemon = True
        self._network_timer.start()

    def set_tof(self, port, enabled):
        """A missing ToF sensor."""
        self.inputs._require(port, "tof")
        sda_pin = self.inputs.port_pins[port - 1][0]
        machine.sim_set_tof_present(sda_pin, not enabled)
        self._mark("tof/{}".format(port), enabled)

    def set_dial(self, enabled):
        """A dial sensor that cannot be read."""
        if self.inputs.dial is None:
            raise ValueError("this board has no dial")
        machine.sim_set_dial_error(enabled)
        self._mark("dial", enabled)

    def set_stuck(self, port, levels):
        """Hold input pins at a level. ``levels``: {"a": 0, 1 or None, "b": ...}.

        None releases a pin. Signals not mentioned are left as they are.
        """
        if self.inputs.port_type(port) == "reserved":
            raise ValueError("port {} is reserved".format(port))
        if not levels or any(v not in (0, 1, None) for v in levels.values()):
            raise ValueError("give a and/or b as 0, 1 or null")
        key = "stuck/{}".format(port)
        held = dict(self.active.get(key, {}))
        for signal, level in levels.items():
            pin = self.inputs.port_pins[port - 1]["ab".index(signal)]
            Pin(pin).sim_hold(level)
            held.pop(signal, None)
            if level is not None:
                held[signal] = level
        self._mark(key, held)

    def _mark(self, key, value):
        if value:
            self.active[key] = value
        else:
            self.active.pop(key, None)

    def _network_back(self):
        self.active.pop("network", None)
        self.on_change()
