"""Sim input and fault commands inside a board process (spec 9.3).

The launcher passes each command down a pipe as one line of JSON. It is checked
against this board's config, applied, and answered with either the new view of
the inputs or the reason it was rejected. Nothing here touches MQTT.
"""

import json
import queue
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
    "fault/network": {"enabled", "duration_ms"},
    "fault/tof": {"enabled"},
    "fault/dial": {"enabled"},
    "fault/stuck": {"a", "b"},
}
# Most output changes sent to the launcher in one message.
CHANGES_PER_REPLY = 100
# Commands whose topic ends without a port or book number.
NO_TARGET = {"dial", "fault/network", "fault/dial"}


def apply_command(inputs, kind, target, text):
    """Apply one command, or raise ValueError and change nothing.

    ``kind`` and ``target`` come from the topic, such as "rfid" and "3", or
    "fault/tof" and "1". ``text`` is the MQTT payload.
    """
    if kind not in PAYLOAD_KEYS:
        raise ValueError("unsupported command {!r}".format(kind))
    if kind in NO_TARGET:
        if target:
            raise ValueError("the {} topic takes no number".format(kind))
        _apply_to_board(inputs, kind, _payload(kind, text))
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
    elif kind == "fault/tof":
        inputs.faults.set_tof(number, _get(payload, "enabled", bool))
    elif kind == "fault/stuck":
        # null is meaningful here (release), so values are checked by faults.
        if any(type(v) not in (int, type(None)) for v in payload.values()):
            raise ValueError("give a and/or b as 0, 1 or null")
        inputs.faults.set_stuck(number, payload)
    else:
        levels = {name: _get(payload, name, int) for name in payload}
        inputs.set_port(number, **levels)


def serve(inputs, commands, replies, watched=None):
    """Answer commands until the launcher closes the pipe.

    ``watched`` is (outputs, queue of their changes), also sent to the launcher.
    """
    lock = threading.Lock()  # the dial and outputs report from their own threads

    def reply(message=None):
        """Send a message, or without one the current view."""
        with lock:
            replies.write(json.dumps(message or {"view": inputs.view()}) + "\n")
            replies.flush()

    inputs.faults.on_change = lambda: _report(reply)
    reply()  # so the launcher knows the starting inputs
    if watched:
        threading.Thread(target=_run_outputs, args=(*watched, reply), daemon=True).start()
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


def _report(reply):
    try:
        reply()
    except (OSError, ValueError):  # the launcher has gone, closing the pipe
        pass


def _run_outputs(outputs, changes, reply):
    # First the starting outputs, with nothing fired.
    fired = []
    try:
        while True:
            reply({"fired": fired, "outputs": outputs.view()})
            fired = _next_changes(changes)
    except (OSError, ValueError):  # the launcher has gone, closing the pipe
        pass


def _next_changes(changes):
    """Wait for a change, then take any others already waiting."""
    found = [changes.get()]
    while len(found) < CHANGES_PER_REPLY:
        try:
            found.append(changes.get_nowait())
        except queue.Empty:
            break
    return found


def _run_dial(dial, reply):
    try:
        dial.run(reply)
    except (OSError, ValueError):  # the launcher has gone, closing the pipe
        pass


def _apply_to_board(inputs, kind, payload):
    if kind == "dial":
        _turn_dial(inputs, payload)
    elif kind == "fault/dial":
        inputs.faults.set_dial(_get(payload, "enabled", bool))
    else:
        options = {}
        if "duration_ms" in payload:
            options["duration_ms"] = _get(payload, "duration_ms", int)
        inputs.faults.set_network(_get(payload, "enabled", bool), **options)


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
