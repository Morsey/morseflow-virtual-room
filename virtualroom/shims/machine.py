"""Fake of MicroPython's ``machine`` module, for running the firmware on a Mac.

Only ``Pin`` exists so far (spec section 2).
"""

# One entry per pin id. The state lives here, not on the Pin object, because on
# real hardware two Pin(5) objects are the same physical pin.
_pins = {}


class _PinState:
    def __init__(self):
        self.mode = Pin.IN
        self.pull = None
        self.output = 0  # level the pin drives when it is an output
        self.driven = None  # level applied from outside; None means undriven


class Pin:
    IN = 0
    OUT = 1
    PULL_UP = 1
    PULL_DOWN = 2

    def __init__(self, id, mode=None, pull=None, value=None):
        self.id = id  # a GPIO number, or a name such as "LED"
        if id not in _pins:
            _pins[id] = _PinState()
        self._state = _pins[id]
        # Plain Pin(id) only looks the pin up and must not reconfigure it.
        if mode is not None or pull is not None or value is not None:
            self.init(mode, pull, value)

    def init(self, mode=None, pull=None, value=None):
        if mode is not None:
            self._state.mode = mode
        # Unlike mode and value, an omitted pull removes any existing pull.
        # Uncertain: this is how MicroPython's RP2 port is understood to behave;
        # it cannot be checked from the firmware source.
        self._state.pull = pull
        if value is not None:
            self.value(value)

    def value(self, level=None):
        """Read the pin, or with an argument set its output level."""
        if level is None:
            return self._read()
        # Stored even on an input, ready for when the pin becomes an output.
        self._state.output = 1 if level else 0
        return None

    def _read(self):
        state = self._state
        if state.mode == Pin.OUT:
            return state.output
        if state.driven is not None:
            return state.driven
        return 1 if state.pull == Pin.PULL_UP else 0

    def sim_drive(self, level):
        """Simulator only: apply an outside level (0 or 1), or None to release."""
        if level not in (0, 1, None):
            raise ValueError("level must be 0, 1 or None")
        self._state.driven = level


def reset_pins():
    """Simulator only: forget all pin state, so tests do not affect each other."""
    _pins.clear()
