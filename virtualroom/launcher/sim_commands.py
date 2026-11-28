"""Sim input commands inside a board process (spec 9.3).

The launcher passes each command down a pipe as one line of JSON. It is checked
against this board's config, applied, and answered with either the new view of
the inputs or the reason it was rejected. Nothing here touches MQTT.
"""

import json

# For each kind of command: the payload keys it accepts.
PAYLOAD_KEYS = {
    "rfid": {"state"},
    "switch": {"active", "signal"},
    "candle": {"sensor_active"},
    "tof": {"distance_mm", "out_of_range"},
    "book": {"state"},
    "port": {"a", "b"},
}


def apply_command(inputs, kind, target, text):
    """Apply one command, or raise ValueError and change nothing.

    ``kind`` and ``target`` come from the topic, such as "rfid" and "3".
    ``text`` is the MQTT payload.
    """
    if kind not in PAYLOAD_KEYS:
        raise ValueError("unsupported input {!r}".format(kind))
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

    def reply(message):
        replies.write(json.dumps(message) + "\n")
        replies.flush()

    reply({"view": inputs.view()})  # so the launcher knows the starting inputs
    for line in commands:
        command = json.loads(line)
        try:
            apply_command(inputs, command["kind"], command["target"], command["payload"])
        except Exception as exc:  # one bad command must not stop the rest
            reply({"error": str(exc), "topic": command["topic"]})
        else:
            reply({"view": inputs.view()})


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
