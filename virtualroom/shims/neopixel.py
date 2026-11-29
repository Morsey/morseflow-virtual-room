"""Fake of MicroPython's ``neopixel`` module (spec section 2)."""

# Colours last written to each data pin, keyed by pin id.
_written = {}
_watcher = None  # told each set of colours written


def sim_watch_pixels(watcher):
    """Simulator only: call ``watcher(pin_id, colours)`` on every write."""
    global _watcher
    _watcher = watcher


class NeoPixel:
    def __init__(self, pin, n):
        self.pin = pin
        self._pixels = [(0, 0, 0)] * n

    def __setitem__(self, index, color):
        # A bad index raises IndexError, as a list does.
        self._pixels[index] = tuple(color)

    def write(self):
        # As on real LEDs, changes only show once they are written.
        _written[self.pin.id] = list(self._pixels)
        if _watcher:
            _watcher(self.pin.id, list(self._pixels))


def sim_pixels(pin_id):
    """Simulator only: colours last written to this pin, or [] if never written.

    These are exactly what the firmware wrote. For strips wired in another
    colour order (such as GRB) the firmware has already reordered them.
    """
    return list(_written.get(pin_id, []))


def reset_pixels():
    """Simulator only: forget all written colours."""
    _written.clear()
    sim_watch_pixels(None)
