"""Fake of MicroPython's ``machine`` module, for running the firmware on a Mac.

Provides ``Pin``, ``Timer``, ``I2C``, ``UART`` and ``idle`` (spec section 2).
Names starting ``sim_`` are for the simulator; the firmware never calls them.
"""

import threading
import time

from sim_uart import UART  # noqa: F401  (the firmware imports it from here)

AS5600_ADDRESS = 0x36  # doorknob dial angle sensor
AS5600_ANGLE_REGISTER = 0x0C
VL53L0X_ADDRESS = 0x29  # ToF distance sensor

# One entry per pin id. The state lives here, not on the Pin object, because on
# real hardware two Pin(5) objects are the same physical pin.
_pins = {}
_watcher = None  # told each level an output pin is given


def sim_watch_pins(watcher):
    """Simulator only: call ``watcher(pin_id, level)`` on every output write.

    Repeats of the same level are passed on too. None stops watching. It may be
    called from a timer thread, so it must be quick.
    """
    global _watcher
    _watcher = watcher


class _PinState:
    def __init__(self):
        self.mode = Pin.IN
        self.pull = None
        self.output = 0  # level the pin drives when it is an output
        self.driven = None  # level applied from outside; None means undriven
        self.held = None  # a stuck-pin fault, which overrides what is driven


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
            self._store(value)
        # Once, after both are set, so no in-between level is ever reported.
        self._report()

    def value(self, level=None):
        """Read the pin, or with an argument set its output level."""
        if level is None:
            return self._read()
        self._store(level)
        self._report()
        return None

    def _store(self, level):
        # Stored even on an input, ready for when the pin becomes an output.
        self._state.output = 1 if level else 0

    def _report(self):
        if _watcher and self._state.mode == Pin.OUT:
            _watcher(self.id, self._state.output)

    def _read(self):
        state = self._state
        if state.mode == Pin.OUT:
            return state.output
        if state.held is not None:
            return state.held
        if callable(state.driven):
            return state.driven()
        if state.driven is not None:
            return state.driven
        return 1 if state.pull == Pin.PULL_UP else 0

    def sim_drive(self, level):
        """Simulator only: apply an outside level (0 or 1), or None to release.

        ``level`` may also be a function returning 0 or 1, called on each read,
        for wiring whose level depends on other pins.
        """
        if not callable(level) and level not in (0, 1, None):
            raise ValueError("level must be 0, 1, None or a function")
        self._state.driven = level

    def sim_hold(self, level):
        """Simulator only: stick an input at 0 or 1, whatever drives it.

        None releases it, back to the level currently being driven.
        """
        if level not in (0, 1, None):
            raise ValueError("level must be 0, 1 or None")
        self._state.held = level


def reset_pins():
    """Simulator only: forget all pin state, so tests do not affect each other."""
    _pins.clear()
    sim_watch_pins(None)


def idle():
    """Called once per pass of the firmware's main loop."""
    # A short sleep stops each virtual board using a whole processor core, and
    # gives timer threads a chance to run.
    time.sleep(0.001)


class Timer:
    """One-shot timer; the callback runs on a helper thread.

    It can fire a few milliseconds later than on a real board.
    """

    ONE_SHOT = 0

    def __init__(self, id=-1):
        self.id = id
        # Held while the callback runs, so deinit() cannot return half way
        # through one. Re-entrant, so a callback may restart its own timer.
        self._lock = threading.RLock()
        self._thread = None

    def init(self, *, period, mode, callback, hard=False):
        """Start the timer, replacing any pending one. ``period`` is in ms."""
        # The firmware only uses one-shot timers. ``hard`` (run as a hardware
        # interrupt) has no equivalent here and is ignored.
        if mode != Timer.ONE_SHOT:
            raise ValueError("only Timer.ONE_SHOT is supported")
        with self._lock:
            self.deinit()
            thread = threading.Timer(period / 1000, lambda: self._fire(thread, callback))
            thread.daemon = True  # a pending pulse must not block process exit
            self._thread = thread
            thread.start()

    def deinit(self):
        with self._lock:
            if self._thread is not None:
                self._thread.cancel()
                self._thread = None

    def _fire(self, thread, callback):
        with self._lock:
            # cancel() is too late once a thread has woken, so check that this
            # one has not been cancelled or replaced in the meantime.
            if thread is not self._thread:
                return
            self._thread = None
            callback(self)


class _DialState:
    def __init__(self):
        self.degrees = 0.0
        self.error = False


class _TofState:
    # Defaults from spec 9.3: present, and well beyond the "near" threshold.
    def __init__(self):
        self.present = True
        self.distance_mm = 1000


_dial = _DialState()
_tofs = {}  # keyed by SDA pin id, which identifies the port a sensor is on


class I2C:
    """An I2C bus with only the devices the firmware looks for."""

    def __init__(self, id, *, sda, scl, freq=400000):
        self.id = id
        self.sda = sda
        self.scl = scl
        self.freq = freq

    def scan(self):
        # Only the ToF code scans, so the dial is not listed here.
        return [VL53L0X_ADDRESS] if sim_tof(self.sda.id).present else []

    def readfrom_mem(self, addr, memaddr, nbytes):
        """Read the dial angle: 12 bits, big-endian, in two bytes."""
        # The dial answers on any bus. Nothing else can be read this way.
        if (addr, memaddr, nbytes) != (AS5600_ADDRESS, AS5600_ANGLE_REGISTER, 2):
            raise OSError("no simulated device for this read")
        if _dial.error:
            raise OSError("simulated dial sensor error")
        # The final % makes angles that round up to 360 degrees read as 0.
        raw = round(_dial.degrees * 4096 / 360) % 4096
        return raw.to_bytes(2, "big")


def sim_set_dial_angle(degrees):
    """Simulator only. Jumps straight there; animating is the launcher's job."""
    _dial.degrees = degrees % 360


def sim_set_dial_error(enabled):
    """Simulator only: make dial reads fail."""
    _dial.error = bool(enabled)


def sim_tof(sda_pin):
    """Simulator only: the state of the ToF sensor on this SDA pin."""
    if sda_pin not in _tofs:
        _tofs[sda_pin] = _TofState()
    return _tofs[sda_pin]


def sim_set_tof_present(sda_pin, present):
    """Simulator only: False behaves like an unplugged sensor."""
    sim_tof(sda_pin).present = bool(present)


def sim_set_tof_distance(sda_pin, distance_mm):
    """Simulator only. 65535 means out of range."""
    if not 0 <= distance_mm <= 65535:
        raise ValueError("distance_mm must be 0 to 65535")
    sim_tof(sda_pin).distance_mm = int(distance_mm)


def reset_i2c():
    """Simulator only: restore the default dial and ToF state."""
    global _dial
    _dial = _DialState()
    _tofs.clear()
