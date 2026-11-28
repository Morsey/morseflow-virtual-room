"""Sim input commands inside a board process (spec 9.3).

The launcher passes each command down a pipe as one line of JSON. It is checked
against this board's config, applied, and answered with either the new view of
the inputs or the reason it was rejected. Nothing here touches MQTT.
"""

import json
import threading

# For each kind of command: the payload keys it accepts.
PAYLOAD_KEYS = {
    "rfid": {"state"},
    "switch": {"active", "signal"},
    "candle": {"sensor_active"},
    "tof": {"distance_mm", "out_of_range"},
    "book": {"state"},
    "port": {"a", "b"},
    "dial": {"angle_degrees", "rate_dps", "direction"},
}


def apply_command(inputs, kind, target, text):
    """Apply one command, or raise ValueError and change nothing.

    ``kind`` and ``target`` come from the topic, such as "rfid" and "3". The
    dial has no target. ``text`` is the MQTT payload.
    """
    if kind not in PAYLOAD_KEYS:
        raise ValueError("unsupported input {!r}".format(kind))
    if kind == "dial":
        if target:
            raise ValueError("the dial topic takes no number")
        _turn_dial(inputs, _payload(kind, text))
        return
    if not (target.isascii() and target.isdigit()):
        raise ValueError("{!r} is not a port or book number".format(target))
    number = int(target)
    payload = _payload(kind, text)
    if kind == "rfid":
        inputs.set_rfid(number, _get(payload, "state", str))
    elif kind == "switch":
        signal = _get(payload, "signal", str) if "signal" in payload else None
        inputs.set_switch(number, _get(payload, "active", bool), signal)
    elif kind == "candle":
        inputs.set_candle(number, _get(payload, "sensor_active", bool))
    elif kind == "tof":
        inputs.set_tof(number, _distance(payload))
    elif kind == "book":
        inputs.set_book(number, _get(payload, "state", str))
    else:
        levels = {name: _get(payload, name, int) for name in payload}
        inputs.set_port(number, **levels)


def serve(inputs, commands, replies):
    """Answer commands until the launcher closes the pipe."""
    lock = threading.Lock()  # the dial reports from its own thread

    def reply(message=None):
        """Send a message, or without one the current view."""
        with lock:
            replies.write(json.dumps(message or {"view": inputs.view()}) + "\n")
            replies.flush()

    reply()  # so the launcher knows the starting inputs
    if inputs.dial is not None:
        threading.Thread(target=_run_dial, args=(inputs.dial, reply), daemon=True).start()
    for line in commands:
        command = json.loads(line)
        try:
            apply_command(inputs, command["kind"], command["target"], command["payload"])
        except Exception as exc:  # one bad command must not stop the rest
            reply({"error": str(exc), "topic": command["topic"]})
        else:
            reply()


def _run_dial(dial, reply):
    try:
        dial.run(reply)
    except (OSError, ValueError):  # the launcher has gone, closing the pipe
        pass


def _turn_dial(inputs, payload):
    options = {}  # anything left out takes the dial's own default
    if "rate_dps" in payload:
        options["rate_dps"] = _number(payload, "rate_dps")
    if "direction" in payload:
        options["direction"] = _get(payload, "direction", str)
    inputs.set_dial(_number(payload, "angle_degrees"), **options)


def _number(payload, key):
    if type(payload.get(key)) not in (int, float):
        raise ValueError("{!r} must be given as a number".format(key))
    return payload[key]


def _payload(kind, text):
    try:
        payload = json.loads(text)
    except ValueError:
        raise ValueError("payload is not valid JSON")
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    unknown = set(payload) - PAYLOAD_KEYS[kind]
    if unknown:
        raise ValueError("unknown keys: {}".format(", ".join(sorted(unknown))))
    return payload


def _get(payload, key, kind):
    # type() rather than isinstance(), so that true is not accepted as 1.
    if type(payload.get(key)) is not kind:
        raise ValueError("{!r} must be given as {}".format(key, kind.__name__))
    return payload[key]


def _distance(payload):
    if set(payload) == {"distance_mm"}:
        return _get(payload, "distance_mm", int)
    if set(payload) == {"out_of_range"} and payload["out_of_range"] is True:
        return 65535
    raise ValueError('give either "distance_mm" or "out_of_range": true')
