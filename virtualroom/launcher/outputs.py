"""What a board's outputs are doing, named after its props.

Turns raw writes to the fake hardware ("pin 4 is high") into changes such as
"knocker 2 on". It sees only what the firmware really drove, never the commands
that were sent. Knows nothing about MQTT or the fake modules themselves.
"""

import threading
import time

from virtualroom.launcher.layout import PORT_TYPES, port_type

# Types whose signal A is their one output. Signal B is an input, or a pixel
# line that is reported through its colours instead.
SIGNAL_A_KINDS = ("demon_knocker", "cross_drop", "candle")
BLACK = (0, 0, 0)


class BoardOutputs:
    def __init__(self, config, pins, report, clock=time.monotonic, wall=time.time):
        """``config`` and ``pins`` are the firmware's modules.

        ``report(change)`` is called for each change. It may run on a timer
        thread and is called with a lock held, so it must only queue the change.
        """
        self.report = report
        self.clock, self.wall = clock, wall  # replaceable in tests
        self.outputs = {}  # key: what view() shows about it
        self._levels = {}  # pin id: (key, level that means "on")
        self._pixels = {}  # pin id: function from colours to (key, value)
        self._on_since = {}
        self._audio = False
        self._lock = threading.Lock()  # timer threads write pins too
        self._add_board_outputs(config, pins)
        for port, pair in enumerate(pins.PORT_PINS, start=1):
            self._add_port(config, pins.PORT_PINS, port, pair)

    def view(self):
        """Every output worth showing, as plain data."""
        with self._lock:
            return {
                key: {k: v for k, v in output.items() if k != "listed"}
                for key, output in self.outputs.items() if output["listed"]
            }

    # ---- told to us by the fake hardware

    def pin_written(self, pin_id, level):
        if pin_id not in self._levels:
            return  # an input, the bookshelf, the onboard LED and so on
        key, on_level = self._levels[pin_id]
        with self._lock:
            self._set(key, level == on_level)

    def pixels_written(self, pin_id, colours):
        if pin_id in self._pixels:
            key, value = self._pixels[pin_id](colours)
            with self._lock:
                self._set(key, value)

    def audio_sent(self, uart_id, name, parameter):
        if not self._audio:
            return
        with self._lock:
            value = dict(self.outputs["audio"]["value"])
            if name == "volume":
                value["volume"] = parameter
            else:
                value["track"] = parameter if name == "play_track" else None
            command = name if name == "stop" else "{} {}".format(name, parameter)
            # Every command counts, even one that repeats the last.
            self._change("audio", value, command=command)

    # ---- changes

    def _set(self, key, value):
        # The firmware often rewrites a level that has not changed.
        if self.outputs[key]["value"] != value:
            self._change(key, value)

    def _change(self, key, value, **extra):
        output = self.outputs[key]
        output["value"] = value
        output["listed"] = True  # even an unconfigured port, once it is used
        change = {k: output[k] for k in ("name", "kind", "port", "value")}
        if "count" in output:
            change["count"] = output["count"]  # a strip's length, for drawing it
        change.update(key=key, at=self.wall(), **extra)
        if value is True:
            self._on_since[key] = self.clock()
        elif value is False and key in self._on_since:
            # How long it was on: the length of a pulse.
            change["ms"] = round((self.clock() - self._on_since.pop(key)) * 1000, 1)
        self.report(change)

    # ---- what the board has

    def _add(self, key, kind, name, port=None, value=False, listed=True):
        self.outputs[key] = {
            "name": name, "kind": kind, "port": port,
            "value": value, "listed": listed,
        }

    def _add_pin(self, pin_id, key, kind, name, port=None, on_level=1, listed=True):
        self._add(key, kind, name, port, listed=listed)
        self._levels[pin_id] = (key, on_level)

    def _add_board_outputs(self, config, pins):
        self._add_pin(pins.OPTIONAL_RELAY, "relay", "relay", "relay")
        if getattr(config, "PROP_POWER_CONTROL_ENABLED", True):
            self._add_pin(pins.PROP_POWER_ENABLE, "power", "power", "switched 5V")
        if getattr(config, "DFPLAYER_ENABLED", True):
            self._audio = True
            self._add("audio", "audio", "audio", value={"track": None, "volume": None})

    def _add_port(self, config, port_pins, port, pair):
        kind = port_type(config, port_pins, port)
        settings = getattr(config, dict((k, n) for n, k in PORT_TYPES).get(kind, ""), {})
        settings = settings.get(port, {})
        if kind == "latch_locks":
            self._add_locks(settings, port, pair)
        elif kind == "neopixel_chase":
            self._add_clock(settings, port, pair)
        elif kind == "output":
            self._add_plain(getattr(config, "OUTPUT_PORTS", {}).get(port, {}), port, pair)
        elif kind in SIGNAL_A_KINDS:
            self._add_signal_a(kind, settings, port, pair)

    def _add_signal_a(self, kind, settings, port, pair):
        if kind == "demon_knocker":
            number = settings.get("knocker", port)
            name = "knocker {}".format(number)
            on_level = 0 if settings.get("solenoid_active_low") else 1
            self._add_pin(pair[0], name, "knocker", name, port, on_level)
            self._add_knocker_led(settings, name + " LED", port, pair[1])
        else:
            name = settings.get("prop") or "{} (port {})".format(kind, port)
            self._add_pin(pair[0], "port {}".format(port), kind, name, port)

    def _add_knocker_led(self, settings, name, port, pin_id):
        order = str(settings.get("pixel_color_order", "RGB")).upper()
        if sorted(order) != ["B", "G", "R"]:
            order = "RGB"
        self._add(name, "led", name, port, value=list(BLACK))

        def colour(colours):
            # The firmware wrote them in the LED's order; show red, green, blue.
            written = dict(zip(order, colours[0]))
            return name, [written[channel] for channel in "RGB"]

        self._pixels[pin_id] = colour

    def _add_locks(self, settings, port, pair):
        for signal, pin_id in zip("ab", pair):
            lock = settings.get("signal_{}_lock".format(signal))
            if lock is not None:
                name = "lock {}".format(lock)
                self._add_pin(pin_id, name, "lock", name, port)
            else:
                self._add_unused(pin_id, port, signal)

    def _add_plain(self, settings, port, pair):
        prop = settings.get("prop")
        for signal, pin_id in zip("ab", pair):
            named = settings.get("signal_{}".format(signal))
            if named or prop:
                name = str(named or "{} {}".format(prop, signal.upper()))
                key = "port {} {}".format(port, signal)
                self._add_pin(pin_id, key, "output", name, port)
            else:
                self._add_unused(pin_id, port, signal)

    def _add_unused(self, pin_id, port, signal):
        """Nothing is configured here, so it shows only if something drives it."""
        name = "port {} {}".format(port, signal)
        self._add_pin(pin_id, name, "output", name + " (unconfigured)", port,
                      listed=False)

    def _add_clock(self, settings, port, pair):
        name = settings.get("prop") or "clock (port {})".format(port)
        key = "port {}".format(port)
        # A port with "segments" is a straight strip (MB-007's vampire LEDs),
        # not a clock face. Its pixels are numbered 1 upwards in strip order,
        # which is what the clock numbering gives when there is no step_count.
        kind = "strip" if settings.get("segments") else "clock"
        self._add(key, kind, name, port, value={})
        if kind == "strip":
            self.outputs[key]["count"] = int(settings.get("pixel_count", 1))
        data = pair[0] if str(settings.get("signal", "b")).lower() == "a" else pair[1]

        def numbers(colours):
            lit = {}
            for index, colour in enumerate(colours):
                if tuple(colour) != BLACK:
                    lit[str(_clock_number(settings, index, len(colours)))] = list(colour)
            return key, lit

        self._pixels[data] = numbers


def _clock_number(settings, index, count):
    """The number a pixel lights, mapped as the firmware's NeoPixelChasePort does."""
    steps = max(1, min(count, int(settings.get("step_count", count))))
    order = settings.get("second_bank_order")
    if order is not None and 0 <= index - steps < len(order):
        return int(order[index - steps])
    if settings.get("reverse_second_bank") and index >= steps:
        return count - index
    return index % steps + 1
