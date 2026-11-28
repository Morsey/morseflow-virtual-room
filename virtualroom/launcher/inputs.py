"""Simulated inputs, given in meaning ("active", "no_card") not voltage (spec 9.3).

Turns each one into pin levels using the board's config. Import this only inside
a board process, where the fake ``machine`` module is available.
"""

from machine import Pin
from sim_bookshelf import ShelfModel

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
        shelf = getattr(config, "BOOKSHELF_MATRIX", None)
        self.shelf = None
        if shelf:
            self.shelf = ShelfModel(
                shelf.get("column_pins", (0, 1, 2, 3, 4)),
                shelf.get("row_pins", (5, 6, 7, 8)),
            )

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

    def set_switch(self, port, active, signal=None):
        """A switch, dual switch (needs ``signal``) or cross-drop reed."""
        signal, settings = self._switch(port, signal)
        active_level = 1 if settings.get("active_value", 0) else 0
        self._drive(port, signal, active_level if active else 1 - active_level)

    def set_candle(self, port, sensor_active):
        self._require(port, "candle")
        active_level = self.config.CANDLE_SENSOR_TRIGGER_VALUE
        self._drive(port, "b", active_level if sensor_active else 1 - active_level)

    def set_book(self, book, state):
        if self.shelf is None:
            raise ValueError("this board has no bookshelf")
        self.shelf.set_book(book, state)

    def apply_defaults(self):
        """How the room starts (spec 9.3). Books are "in" from the start, and
        the ToF and dial defaults are built into the fake I2C devices."""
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
