"""MicroPython's tick functions, added to CPython's ``time`` module (spec section 2).

This file cannot be called time.py: the built-in ``time`` module always wins.
Call ``install()`` before importing any firmware.
"""

import time

# Ticks wrap back to 0 after this many counts.
# Uncertain: 2**30 is the usual value on 32-bit MicroPython ports; it cannot be
# checked from the firmware source.
TICKS_PERIOD = 1 << 30
_HALF_PERIOD = TICKS_PERIOD // 2


def ticks_ms():
    # Monotonic, so changing the Mac's clock cannot disturb firmware timing.
    return (time.monotonic_ns() // 1_000_000) % TICKS_PERIOD


def ticks_us():
    return (time.monotonic_ns() // 1_000) % TICKS_PERIOD


def ticks_add(ticks, delta):
    return (ticks + delta) % TICKS_PERIOD


def ticks_diff(end, start):
    """Signed ``end - start``, correct across a wrap if under half a period."""
    return (end - start + _HALF_PERIOD) % TICKS_PERIOD - _HALF_PERIOD


def install():
    for function in (ticks_ms, ticks_us, ticks_add, ticks_diff):
        setattr(time, function.__name__, function)
