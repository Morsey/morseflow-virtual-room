"""Simulated inputs, given in meaning ("active", "no_card") not voltage (spec 9.3).

Turns each one into pin levels using the board's config. Import this only inside
a board process, where the fake ``machine`` module is available.
"""

import machine
from machine import Pin
from sim_bookshelf import ShelfModel

from virtualroom.launcher.dial import DEFAULT_RATE_DPS, Dial
from virtualroom.launcher.faults import BoardFaults

# Config dictionaries in the firmware's order of precedence (spec 5): a port
# listed in two of them takes the first.
PORT_TYPES = (
    ("TOF_PORTS", "tof"),
    ("CANDLE_PORTS", "candle"),
    ("DEMON_KNOCKER_PORTS", "demon_knocker"),
    ("NEOPIXEL_CHASE_PORTS", "neopixel_chase"),
    ("LATCH_LOCK_PORTS", "latch_locks"),
    ("CROSS_DROP_PORTS", "cross_drop"),
    ("RFID_INPUT_PORTS", "rfid_input"),
    ("SWITCH_INPUT_PORTS", "switch_input"),
    ("DUAL_SWITCH_INPUT_PORTS", "dual_switch_input"),
)
# state: (is the "correct" line high, is the "wrong" line high)
RFID_STATES = {
    "no_card": (False, False),
    "correct": (True, False),
    "wrong": (False, True),
    "invalid": (True, True),
}


class BoardInputs:
    def __init__(self, config, port_pins):
        """``config`` is the firmware's config; ``port_pins`` its (A, B) pairs."""
        self.config = config
        self.port_pins = port_pins
        # What each input is currently set to, for view(). Keys are strings, as
        # they appear in JSON: "3", or "7a" for one side of a dual switch.
        self.values = {name: {} for name in ("rfid", "switch", "candle", "tof", "port")}
        shelf = getattr(config, "BOOKSHELF_MATRIX", None)
        self.shelf = None
        if shelf:
            self.shelf = ShelfModel(
                shelf.get("column_pins", (0, 1, 2, 3, 4)),
                shelf.get("row_pins", (5, 6, 7, 8)),
            )

        knob = getattr(config, "DOORKNOB_PUZZLE", None)
        self.dial = None
        if knob:
            sign = 1 if int(knob.get("clockwise_sign", 1)) >= 0 else -1
            self.dial = Dial(sign)
        self.faults = BoardFaults(self)

    def port_type(self, port):
        if port not in range(1, len(self.port_pins) + 1):
            raise ValueError("no port {!r}".format(port))
        # Pins taken by the bookshelf or dial override the port dictionaries.
        if self._claimed_pins() & set(self.port_pins[port - 1]):
            return "reserved"
        for name, kind in PORT_TYPES:
            if port in getattr(self.config, name):
                return kind
        return "output"

    def set_rfid(self, port, state):
        self._require(port, "rfid_input")
        if state not in RFID_STATES:
            raise ValueError("unknown RFID state {!r}".format(state))
        correct, wrong = RFID_STATES[state]
        settings = self.config.RFID_INPUT_PORTS[port]
        # Read the same way as the firmware: "a" means A, anything else B.
        correct_signal = "a" if settings.get("correct_signal", "a") == "a" else "b"
        wrong_signal = "a" if settings.get("wrong_signal", "b") == "a" else "b"
        self._drive(port, correct_signal, int(correct))
        self._drive(port, wrong_signal, int(wrong))
        self._remember("rfid", str(port), state, port, (correct_signal, wrong_signal))

    def set_switch(self, port, active, signal=None):
        """A switch, dual switch (needs ``signal``) or cross-drop reed."""
        signal, settings = self._switch(port, signal)
        active_level = 1 if settings.get("active_value", 0) else 0
        self._drive(port, signal, active_level if active else 1 - active_level)
        dual = self.port_type(port) == "dual_switch_input"
        key = "{}{}".format(port, signal if dual else "")
        self._remember("switch", key, bool(active), port, (signal,))

    def set_candle(self, port, sensor_active):
        self._require(port, "candle")
        active_level = self.config.CANDLE_SENSOR_TRIGGER_VALUE
        self._drive(port, "b", active_level if sensor_active else 1 - active_level)
        self._remember("candle", str(port), bool(sensor_active), port, ("b",))

    def set_tof(self, port, distance_mm):
        """``distance_mm`` of 65535 means out of range."""
        self._require(port, "tof")
        sda_pin = self.port_pins[port - 1][0]
        machine.sim_set_tof_distance(sda_pin, distance_mm)
        shown = "out_of_range" if distance_mm == 65535 else distance_mm
        self.values["tof"][str(port)] = shown

    def set_port(self, port, a=None, b=None):
        """Raw signal levels, for anything not modelled above (spec 9.3).

        Has no effect on a signal while the firmware drives it as an output.
        """
        if self.port_type(port) == "reserved":
            raise ValueError("port {} is reserved".format(port))
        given = {s: level for s, level in (("a", a), ("b", b)) if level is not None}
        if not given or any(level not in (0, 1) for level in given.values()):
            raise ValueError("give a and/or b as 0 or 1")
        for signal, level in given.items():
            self._drive(port, signal, level)
            self._forget_meaning(port, signal)
        self.values["port"].setdefault(str(port), {}).update(given)

    def set_book(self, book, state):
        if self.shelf is None:
            raise ValueError("this board has no bookshelf")
        self.shelf.set_book(book, state)

    def set_dial(self, angle_degrees, rate_dps=DEFAULT_RATE_DPS, direction=None):
        """Start turning the dial towards an angle (spec 7.2)."""
        if self.dial is None:
            raise ValueError("this board has no dial")
        self.dial.turn(angle_degrees, rate_dps, direction)

    def view(self):
        """Every input the board has, in the same terms as the commands."""
        view = {name: dict(values) for name, values in self.values.items() if values}
        if "port" in view:
            view["port"] = {port: dict(levels) for port, levels in view["port"].items()}
        if self.shelf is not None:
            view["books"] = {str(n): state for n, state in self.shelf.books.items()}
        if self.dial is not None:
            view["dial"] = round(self.dial.angle, 2)  # where it is now
        if self.faults.active:
            view["faults"] = dict(self.faults.active)
        return view

    def apply_defaults(self):
        """How the room starts (spec 9.3). Books are "in" and the dial is at 0
        from the start."""
        for port in range(1, len(self.port_pins) + 1):
            kind = self.port_type(port)
            if kind == "rfid_input":
                self.set_rfid(port, "no_card")
            elif kind in ("switch_input", "cross_drop"):
                self.set_switch(port, False)
            elif kind == "dual_switch_input":
                self.set_switch(port, False, "a")
                self.set_switch(port, False, "b")
            elif kind == "candle":
                self.set_candle(port, False)
            elif kind == "tof":
                self.set_tof(port, 1000)

    def _remember(self, group, key, value, port, signals):
        """Record a value, which replaces any raw levels on those signals."""
        self.values[group][key] = value
        raw = self.values["port"].get(str(port), {})
        for signal in signals:
            raw.pop(signal, None)
        if not raw:
            self.values["port"].pop(str(port), None)

    def _forget_meaning(self, port, signal):
        """A raw level means the earlier value may no longer be true."""
        kind = self.port_type(port)
        if kind == "rfid_input":
            self.values["rfid"].pop(str(port), None)
        elif kind == "candle" and signal == "b":
            self.values["candle"].pop(str(port), None)
        elif kind == "dual_switch_input":
            self.values["switch"].pop("{}{}".format(port, signal), None)
        elif kind in ("switch_input", "cross_drop"):
            if signal == self._switch(port, None)[0]:
                self.values["switch"].pop(str(port), None)

    def _switch(self, port, signal):
        """Which signal a switch is on, and its settings."""
        kind = self.port_type(port)
        if kind == "dual_switch_input":
            if signal not in ("a", "b"):
                raise ValueError("port {} needs signal 'a' or 'b'".format(port))
            return signal, self.config.DUAL_SWITCH_INPUT_PORTS[port].get(signal, {})
        if kind == "switch_input":
            settings = self.config.SWITCH_INPUT_PORTS[port]
            wired = "b" if str(settings.get("signal", "a")).lower() == "b" else "a"
        elif kind == "cross_drop":
            settings = self.config.CROSS_DROP_PORTS[port]
            wired = "b"  # the reed; signal A is the solenoid
        else:
            raise ValueError("port {} has no switch (it is {})".format(port, kind))
        if signal not in (None, wired):
            raise ValueError("port {} switch is on signal {}".format(port, wired))
        return wired, settings

    def _require(self, port, kind):
        found = self.port_type(port)
        if found != kind:
            raise ValueError("port {} is {}, not {}".format(port, found, kind))

    def _claimed_pins(self):
        claimed = set()
        shelf = getattr(self.config, "BOOKSHELF_MATRIX", None)
        if shelf:
            claimed.update(shelf.get("column_pins", (0, 1, 2, 3, 4)))
            claimed.update(shelf.get("row_pins", (5, 6, 7, 8)))
        knob = getattr(self.config, "DOORKNOB_PUZZLE", None)
        if knob:
            claimed.update((knob.get("sda_pin", 10), knob.get("scl_pin", 11)))
        return claimed

    def _drive(self, port, signal, level):
        pin_a, pin_b = self.port_pins[port - 1]
        Pin(pin_a if signal == "a" else pin_b).sim_drive(level)
