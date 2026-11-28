"""What a board has on each port, read from its config (spec 5 and 9.1).

Used by the board process and the control panel, so it must not import the fake
hardware.
"""

# Config dictionaries in the firmware's order of precedence (spec 5): a port
# listed in two of them takes the first.
PORT_TYPES = (
    ("TOF_PORTS", "tof"),
    ("CANDLE_PORTS", "candle"),
    ("DEMON_KNOCKER_PORTS", "demon_knocker"),
    ("NEOPIXEL_CHASE_PORTS", "neopixel_chase"),
    ("LATCH_LOCK_PORTS", "latch_locks"),
    ("CROSS_DROP_PORTS", "cross_drop"),
    ("RFID_INPUT_PORTS", "rfid_input"),
    ("SWITCH_INPUT_PORTS", "switch_input"),
    ("DUAL_SWITCH_INPUT_PORTS", "dual_switch_input"),
)


def claimed_pins(config):
    """Pins taken by the bookshelf or dial."""
    claimed = set()
    shelf = getattr(config, "BOOKSHELF_MATRIX", None)
    if shelf:
        claimed.update(shelf.get("column_pins", (0, 1, 2, 3, 4)))
        claimed.update(shelf.get("row_pins", (5, 6, 7, 8)))
    knob = getattr(config, "DOORKNOB_PUZZLE", None)
    if knob:
        claimed.update((knob.get("sda_pin", 10), knob.get("scl_pin", 11)))
    return claimed


def port_type(config, port_pins, port):
    """``port_pins`` is the firmware's (signal A, signal B) pin pairs."""
    if port not in range(1, len(port_pins) + 1):
        raise ValueError("no port {!r}".format(port))
    # Pins taken by the bookshelf or dial override the port dictionaries.
    if claimed_pins(config) & set(port_pins[port - 1]):
        return "reserved"
    for name, kind in PORT_TYPES:
        if port in getattr(config, name, {}):
            return kind
    return "output"


def board_layout(config, port_pins):
    """The controls a board needs, as plain data for the panel.

    Prop and sensor names are only labels: commands use port numbers.
    """
    inputs, stuck_ports = [], []
    for port in range(1, len(port_pins) + 1):
        kind = port_type(config, port_pins, port)
        if kind == "reserved":
            continue
        stuck_ports.append(port)
        names = {kind: name for name, kind in PORT_TYPES}
        settings = getattr(config, names.get(kind, ""), {}).get(port, {})
        if kind in ("rfid_input", "switch_input", "cross_drop", "candle", "tof"):
            inputs.append({"port": port, "type": kind, "label": _label(settings)})
        elif kind == "dual_switch_input":
            for signal in ("a", "b"):
                label = _label(settings.get(signal, {}))
                inputs.append(
                    {"port": port, "type": kind, "signal": signal, "label": label}
                )
    knob = getattr(config, "DOORKNOB_PUZZLE", None)
    sign = 1 if int((knob or {}).get("clockwise_sign", 1)) >= 0 else -1
    return {
        "inputs": inputs,
        "stuck_ports": stuck_ports,
        "books": bool(getattr(config, "BOOKSHELF_MATRIX", None)),
        "dial": {"clockwise_sign": sign} if knob else None,
    }


def _label(settings):
    prop, sensor = settings.get("prop"), settings.get("sensor")
    # A sensor name adds nothing if it just repeats the prop or is a number.
    if isinstance(sensor, str) and sensor != prop:
        return "{} ({})".format(prop, sensor) if prop else sensor
    return prop or ""
