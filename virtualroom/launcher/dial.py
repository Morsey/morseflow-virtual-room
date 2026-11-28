"""Turns the simulated doorknob dial over time (spec 7.2).

The firmware builds up progress from small changes between its readings, so a
dial that jumped straight to a new angle would not register properly. Import
this only inside a board process, where the fake ``machine`` module exists.
"""

import threading
import time

import machine

DEFAULT_RATE_DPS = 120
# Much faster, and one jump between readings could look like turning backwards.
MAX_RATE_DPS = 1000
TICK_S = 0.01
# However long the Mac stalls, the dial never moves further than this at once.
MAX_STEP_S = 0.05
REPORT_EVERY_S = 0.25  # how often the angle is reported while turning


class Dial:
    def __init__(self, clockwise_sign=1):
        """``clockwise_sign`` is the board's setting: 1 if "cw" raises the angle."""
        self.clockwise_sign = clockwise_sign
        self.angle = 0.0
        self._target = 0.0
        self._remaining = 0.0  # signed degrees still to turn
        self._rate = DEFAULT_RATE_DPS
        self._since_report = 0.0
        self._lock = threading.Lock()  # commands and ticks come from two threads
        machine.sim_set_dial_angle(0)

    def turn(self, target, rate=DEFAULT_RATE_DPS, direction=None):
        """Start turning, replacing any turn already under way.

        Without a ``direction`` ("cw" or "ccw") the shortest way is taken, and
        "cw" when both ways are equal.
        """
        if not 0 <= target <= 359.99:
            raise ValueError("angle_degrees must be 0 to 359.99")
        if not 0 < rate <= MAX_RATE_DPS:
            raise ValueError("rate_dps must be above 0, up to {}".format(MAX_RATE_DPS))
        if direction not in (None, "cw", "ccw"):
            raise ValueError("direction must be 'cw' or 'ccw'")
        with self._lock:
            self._target = float(target)
            self._remaining = self._travel(self._target, direction)
            self._rate = rate
            self._since_report = 0.0

    def advance(self, seconds):
        """Move on by this much time. True when the new angle should be reported."""
        with self._lock:
            if not self._remaining:
                return False
            seconds = min(seconds, MAX_STEP_S)
            step = self._rate * seconds
            self._since_report += seconds
            if step >= abs(self._remaining):
                self.angle, self._remaining = self._target, 0.0
            else:
                step = step if self._remaining > 0 else -step
                self.angle = (self.angle + step) % 360
                self._remaining -= step
            machine.sim_set_dial_angle(self.angle)
            if self._remaining and self._since_report < REPORT_EVERY_S:
                return False
            self._since_report = 0.0
            return True

    def run(self, report):
        """Keep the dial moving, calling ``report()``. Runs until it raises."""
        last = time.monotonic()
        while True:
            time.sleep(TICK_S)
            now = time.monotonic()
            if self.advance(now - last):
                report()
            last = now

    def _travel(self, target, direction):
        """Signed degrees from here to ``target``; positive raises the angle."""
        upwards = (target - self.angle) % 360
        if direction is None:
            if upwards == 180:
                return 180.0 * self.clockwise_sign
            return upwards if upwards < 180 else upwards - 360
        raise_angle = (direction == "cw") == (self.clockwise_sign > 0)
        return upwards if raise_angle else -((360 - upwards) % 360)
