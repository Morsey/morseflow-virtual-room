"""Output commands to boards (spec 9.4). The only place the monitor publishes.

The page chooses an action and some values; the topic and message are built
here, from a fixed list, so nothing else can be sent. Commands need the monitor
to be armed, and only ever go to a board's cmd/ topics.
"""

import json
import re
import threading
import time

ARMED_FOR_S = 300  # disarms after this long without a command
MAX_STEPS = 100
# Every command topic the monitor may use, after morseflow/<site>/<room>/.
ALLOWED_TOPIC = re.compile(
    r"[A-Za-z0-9_-]+/cmd/(power|relay|status|audio|sequence|doorknob/(reset|config)|"
    r"port/\d+|latch_lock/[A-Za-z0-9_-]+|demon_knocker/\d+|demon_led/\d+)"
)
STEP_KEYS = {
    "led": {"action", "led", "pixel", "after_ms"},
    "knocker": {"action", "knocker", "knocks", "knock_ms", "pause_ms", "pixel",
                "pixel_pulse", "after_ms"},
}


class Refused(Exception):
    """The command was not sent."""


class NeedsConfirmation(Exception):
    """Ask the user, then send again with confirmed=True."""


class Commander:
    def __init__(self, model, client, profile, site, room, clock=time.monotonic):
        self.model, self.client, self.profile = model, client, profile
        self.root = "morseflow/{}/{}/".format(site, room)
        self.clock = clock  # replaceable in tests
        self._armed_until = None  # off at startup
        self._lock = threading.RLock()

    def use(self, client, profile):
        """Send through another connection from now on. Always disarms."""
        with self._lock:
            self.disarm()
            self.client, self.profile = client, profile

    # ---- arming

    def arm(self, confirmed=False):
        with self._lock:
            if not self.model.connected:
                raise Refused("not connected to the broker")
            if self.profile == "real" and not confirmed:
                raise NeedsConfirmation(
                    "Arm commands to the REAL ROOM? They will act on real props."
                )
            self._armed_until = self.clock() + ARMED_FOR_S

    def disarm(self):
        with self._lock:
            self._armed_until = None

    def armed_seconds(self):
        """Seconds left, or None when disarmed."""
        with self._lock:
            if self._armed_until is None:
                return None
            left = self._armed_until - self.clock()
            if left <= 0 or not self.model.connected:
                self._armed_until = None
                return None
            return int(left)

    # ---- sending

    def send(self, board, action, values, confirmed=False):
        """Check and send one command. Returns (topic, message) as sent."""
        with self._lock:
            if self.armed_seconds() is None:
                raise Refused("commands are not armed")
            state = self._online_state(board)
            builder = BUILDERS.get(action) if isinstance(action, str) else None
            if builder is None or not isinstance(values, dict):
                raise Refused("unknown command")
            suffix, message, warning = builder(state, dict(values))
            if warning and not confirmed:
                raise NeedsConfirmation("{}: {}".format(board, warning))
            topic = self._publish(board, suffix, json.dumps(message))
            self._armed_until = self.clock() + ARMED_FOR_S
            return topic, message

    def _online_state(self, board):
        if board not in self.model.boards or self.model.health(board) != "online":
            raise Refused("the board is not online")
        state = self.model.boards[board].state
        if not state:
            raise Refused("the board has not reported its state yet")
        return state

    def _publish(self, board, suffix, payload):
        path = "{}/cmd/{}".format(board, suffix)
        if not ALLOWED_TOPIC.fullmatch(path):
            raise Refused("that topic is not allowed")
        topic = self.root + path
        if not self.client.is_connected():
            raise Refused("not connected to the broker")
        # QoS 0 and not retained: a command is sent now or not at all. Nothing
        # is stored to be replayed later, when a lock opening would be a surprise.
        if self.client.publish(topic, payload, qos=0, retain=False).rc != 0:
            raise Refused("the command could not be sent")
        return topic


# ---- one builder per action: (state, values) -> (suffix, message, warning)


def _take(values, key, check, optional=False):
    if key not in values:
        if optional:
            return None
        raise Refused("missing {}".format(key))
    return check(key, values.pop(key))


def _done(values, suffix, message, warning=None):
    if values:
        raise Refused("unexpected values: {}".format(", ".join(sorted(values))))
    return suffix, message, warning


def _whole(low, high):
    def check(key, value):
        # type() rather than isinstance(), so that true is not accepted as 1.
        if type(value) is not int or not low <= value <= high:
            raise Refused("{} must be a whole number, {} to {}".format(key, low, high))
        return value

    return check


def _yes_no(key, value):
    if type(value) is not bool:
        raise Refused("{} must be true or false".format(key))
    return value


def _choice(*options):
    def check(key, value):
        if value not in options:
            raise Refused("{} must be one of {}".format(key, ", ".join(options)))
        return value

    return check


def _colour(key, value):
    if not isinstance(value, list) or len(value) != 3:
        raise Refused("{} must be [red, green, blue]".format(key))
    return [_whole(0, 255)(key, part) for part in value]


def _port(state, values, wanted):
    """The port number in ``values``, checked to be of a kind in ``wanted``."""
    number = _take(values, "port", _whole(1, 8))
    port = (state.get("ports") or {}).get(str(number)) or {}
    if not wanted(port):
        raise Refused("port {} cannot do that".format(number))
    return number


def _is_mode(mode):
    return lambda port: port.get("mode") == mode


def _is_clock(port):
    return "pixel_count" in port and "numbers_on" in port and not port.get("segments")


def _is_strip(port):
    """A straight LED strip lit in numbered sections (MB-007's vampire LEDs)."""
    return "pixel_count" in port and "numbers_on" in port and bool(port.get("segments"))


def _knockers(state):
    return {
        port.get("knocker") for port in (state.get("ports") or {}).values()
        if port.get("mode") == "demon_knocker"
    }


def _knocker(state, values):
    number = _take(values, "knocker", _whole(0, 1000))
    if number not in _knockers(state):
        raise Refused("no knocker {} on this board".format(number))
    return number


def _latch(state, values):
    labels = {str(lock.get("lock")) for lock in state.get("latch_locks") or []}
    lock = str(values.pop("lock", ""))
    if lock not in labels:
        raise Refused("no lock {!r} on this board".format(lock))
    message = {"open": True}
    duration = _take(values, "duration_ms", _whole(1, 10000), optional=True)
    if duration is not None:
        message["duration_ms"] = duration
    return _done(values, "latch_lock/" + lock, message)


def _led(state, values):
    number = _knocker(state, values)
    pixel = _take(values, "pixel", _colour)
    return _done(values, "demon_led/{}".format(number), {"pixel": pixel})


def _led_off(state, values):
    number = _knocker(state, values)
    return _done(values, "demon_led/{}".format(number), {"off": True})


def _knock(state, values):
    number = _knocker(state, values)
    message = {"knocks": _take(values, "knocks", _whole(1, 20))}
    for key, check in (("knock_ms", _whole(1, 2000)), ("pause_ms", _whole(0, 5000)),
                       ("pixel", _colour)):
        value = _take(values, key, check, optional=True)
        if value is not None:
            message[key] = value
    return _done(values, "demon_knocker/{}".format(number), message)


def _knocker_off(state, values):
    number = _knocker(state, values)
    return _done(values, "demon_knocker/{}".format(number), {"off": True})


def _json_list(key, text):
    try:
        value = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        value = None
    if not isinstance(value, list) or not 0 < len(value) <= MAX_STEPS:
        raise Refused("{} must be a JSON list of 1 to {} items".format(key, MAX_STEPS))
    if not all(isinstance(item, dict) for item in value):
        raise Refused("each item in {} must be an object".format(key))
    return value


def _sequence(state, values):
    steps = _take(values, "steps", _json_list)
    knockers = _knockers(state)
    for number, step in enumerate(steps, 1):
        _check_step(step, knockers, "step {}".format(number))
    return _done(values, "sequence", {"steps": steps})


def _check_step(step, knockers, name):
    action = step.get("action")
    if action not in STEP_KEYS:
        raise Refused('{}: "action" must be "led" or "knocker"'.format(name))
    unknown = set(step) - STEP_KEYS[action]
    if unknown:
        raise Refused("{}: unknown {}".format(name, ", ".join(sorted(unknown))))
    target = "led" if action == "led" else "knocker"
    if type(step.get(target)) is not int or step[target] not in knockers:
        raise Refused('{}: "{}" must be a knocker on this board'.format(name, target))
    if action == "led" and "pixel" not in step:
        raise Refused('{}: a "led" step needs a "pixel"'.format(name))
    checks = {"pixel": _colour, "pixel_pulse": _yes_no, "knocks": _whole(1, 20),
              "knock_ms": _whole(1, 2000), "pause_ms": _whole(0, 5000),
              "after_ms": _whole(0, 60000)}
    for key, check in checks.items():
        if key in step:
            check("{} {}".format(name, key), step[key])


def _sequence_stop(state, values):
    if not _knockers(state):
        raise Refused("this board has no knockers")
    return _done(values, "sequence", {"stop": True})


def _candle(state, values):
    number = _port(state, values, _is_mode("candle"))
    if _take(values, "on", _yes_no):
        message = {"on": True}
        duration = _take(values, "duration_ms", _whole(1, 3_600_000), optional=True)
        if duration is not None:
            message["duration_ms"] = duration
    else:
        message = {"off": True}
    return _done(values, "port/{}".format(number), message)


def _numbers(key, value):
    if not isinstance(value, list) or not value:
        raise Refused("{} must list some clock numbers".format(key))
    return [_whole(1, 12)(key, number) for number in value]


def _clock(state, values):
    number = _port(state, values, _is_clock)
    show = _take(values, "show", _choice("on", "off"))
    message = {"numbers_" + show: _take(values, "numbers", _numbers)}
    colour = _take(values, "color", _colour, optional=True)
    if colour is not None and show == "on":
        message["color"] = colour
    return _done(values, "port/{}".format(number), message)


def _clock_off(state, values):
    number = _port(state, values, _is_clock)
    return _done(values, "port/{}".format(number), {"all_off": True})


def _leds(state, values):
    number = _port(state, values, _is_strip)
    show = _take(values, "show", _choice(
        "on", "off", "cycle", "rainbow", "pulse", "all_off"))
    colour = _take(values, "color", _colour, optional=True)
    if show in ("on", "off"):
        sections = state["ports"][str(number)].get("step_count", 1)
        chosen = _take(values, "numbers", _sections(sections))
        message = {"numbers_" + show: chosen}
    elif show == "all_off":
        message = {"all_off": True}
    else:
        message = {show: "start"}
    # The firmware takes a colour only for lighting sections and for the pulse.
    if colour is not None and show in ("on", "pulse"):
        message["color"] = colour
    return _done(values, "port/{}".format(number), message)


def _sections(count):
    def check(key, value):
        if not isinstance(value, list) or not value:
            raise Refused("{} must list some sections".format(key))
        return [_whole(1, count)(key, number) for number in value]

    return check


def _audio(state, values):
    message = {}
    for key, name, check in (("volume", "volume", _whole(0, 30)),
                             ("track", "play_track", _whole(1, 65535)),
                             ("stop", "stop", _yes_no)):
        value = _take(values, key, check, optional=True)
        if value is not None and value is not False:
            message[name] = value
    if not message:
        raise Refused("give a volume, a track or stop")
    return _done(values, "audio", message)


def _output(state, values):
    number = _port(state, values, _is_mode("output"))
    signal = _take(values, "signal", _choice("a", "b"))
    value = _take(values, "value", _choice("high", "low", "pulse"))
    if value == "pulse":
        level = {"pulse_ms": _take(values, "pulse_ms", _whole(1, 60000))}
    else:
        level = value == "high"
    return _done(values, "port/{}".format(number), {signal: level})


def _power(state, values):
    if state.get("prop_5v_enabled") is None:
        raise Refused("this board's 5V is not switched")
    enabled = _take(values, "enabled", _yes_no)
    warning = None if enabled else (
        "switch the 5V off? This resets every PIB on the board."
    )
    return _done(values, "power", {"enabled": enabled}, warning)


def _relay(state, values):
    return _done(values, "relay", {"enabled": _take(values, "enabled", _yes_no)})


def _status(state, values):
    return _done(values, "status", {}, (
        "ask for a status refresh? A known firmware fault makes the board drop "
        "its connection for a few seconds."
    ))


def _need_dial(state):
    if not state.get("doorknob"):
        raise Refused("this board has no dial")


def _dial_reset(state, values):
    _need_dial(state)
    return _done(values, "doorknob/reset", {})


def _dial_config(state, values):
    _need_dial(state)
    sequence = _take(values, "sequence", _json_list)
    for step in sequence:
        target = step.get("target")
        if set(step) - {"target", "direction", "min_travel"} or not (
            type(target) in (int, float) and 0 <= target < 360
        ):
            raise Refused('each step needs a "target" from 0 up to 360, and may '
                          'have "direction" and "min_travel"')
        if step.get("direction", "either") not in ("cw", "ccw", "either"):
            raise Refused('"direction" must be cw, ccw or either')
        travel = step.get("min_travel", 0)
        if type(travel) not in (int, float) or not 0 <= travel <= 3600:
            raise Refused('"min_travel" must be 0 to 3600')
    save = _take(values, "save", _yes_no)
    warning = (
        "save this combination? It stays on the board, replacing the configured "
        "one after every restart."
    ) if save else None
    return _done(values, "doorknob/config",
                 {"sequence": sequence, "save": save}, warning)


BUILDERS = {
    "latch": _latch, "led": _led, "led_off": _led_off, "knock": _knock,
    "knocker_off": _knocker_off, "sequence": _sequence,
    "sequence_stop": _sequence_stop, "candle": _candle, "clock": _clock,
    "clock_off": _clock_off, "leds": _leds, "audio": _audio, "output": _output,
    "power": _power, "relay": _relay, "status": _status,
    "dial_reset": _dial_reset, "dial_config": _dial_config,
}
