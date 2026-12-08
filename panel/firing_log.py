"""The firing log: what the outputs have done, oldest first.

Built from the view/fired messages, tidied so it stays readable: a short pulse
is one entry, and a repeating clock pattern is folded into one.
"""

from collections import deque

LENGTH = 500
# An output off again within this long is a pulse, shown on one line. Anything
# longer gets its own "off" line, so the order of events stays visible.
PULSE_MS = 2000
# Clock changes closer together than this can belong to one repeating pattern.
REPEAT_GAP_S = 2
# An LED strip effect (rainbow, pulse) redraws about 25 times a second. Changes
# this close together are one animation, shown as one line.
ANIMATION_GAP_S = 0.25


class FiringLog:
    """Not thread-safe: the caller holds a lock."""

    def __init__(self):
        self.version = 0  # goes up on every change, so the page knows to redraw
        self.clear()

    def clear(self):
        self.entries = deque(maxlen=LENGTH)  # lost on restart, by design
        self._turned_on = {}  # (board, output): its entry, while on
        self._clocks = {}  # (board, output): the pattern it is showing
        self._strips = {}  # (board, output): its latest entry
        self.version += 1

    def add(self, board, change):
        entry = dict(change, board=board)
        output = (board, change.get("key"))
        self.version += 1
        if change.get("kind") == "clock":
            self._add_clock(output, entry)
            return
        if change.get("kind") == "strip":
            self._add_strip(output, entry)
            return
        value = change.get("value")
        if value is False and self._end_pulse(output, change.get("ms")):
            return
        if value is True:
            self._turned_on[output] = entry
        self.entries.append(entry)

    def _end_pulse(self, output, ms):
        """Add the length to the "on" entry, if this ends a short pulse."""
        started = self._turned_on.pop(output, None)
        if started is None or ms is None or ms > PULSE_MS:
            return False
        # The entry may have dropped off the end of a busy log.
        for index, entry in enumerate(self.entries):
            if entry is started:
                # Replaced, not altered: a snapshot may still hold the old one.
                self.entries[index] = dict(started, pulse_ms=ms)
                return True
        return False

    def _add_clock(self, output, entry):
        """Log each new picture; fold returns to recent ones into one entry."""
        value, at = entry.get("value"), entry.get("at", 0)
        pattern = self._clocks.get(output)
        if pattern is None or at - pattern["at"] > REPEAT_GAP_S:
            pattern = self._clocks[output] = {"seen": [], "folded": None}
        pattern["at"] = at
        if value not in pattern["seen"]:
            pattern["seen"].append(value)
            pattern["folded"] = None
        else:
            before = pattern["folded"]
            entry["repeats"] = before["repeats"] + 1 if before else 1
            if before in self.entries:
                self.entries.remove(before)  # it moves to the newest place
            pattern["folded"] = entry
        self.entries.append(entry)

    def _add_strip(self, output, entry):
        """As a clock, except that a fast animation stays on one line."""
        previous = self._strips.get(output)
        # "All off" always gets its own line, so the end of an effect is seen.
        fast = (
            previous is not None
            and entry.get("value")
            and previous.get("value")
            and entry.get("at", 0) - previous.get("at", 0) < ANIMATION_GAP_S
            and previous in self.entries
        )
        self._strips[output] = entry
        if fast:
            entry["frames"] = previous.get("frames", 1) + 1
            self.entries.remove(previous)  # it moves to the newest place
            self.entries.append(entry)
        else:
            self._add_clock(output, entry)
