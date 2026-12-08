import types

import pytest

from virtualroom.launcher.layout import PORT_TYPES
from virtualroom.launcher.outputs import BoardOutputs

PORT_PINS = ((2, 3), (4, 5), (6, 7), (8, 9), (10, 11), (12, 26), (13, 27), (14, 28))
PINS = types.SimpleNamespace(
    PORT_PINS=PORT_PINS, PROP_POWER_ENABLE=15, OPTIONAL_RELAY=22
)


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


def make(**settings):
    config = types.SimpleNamespace(**{name: {} for name, _ in PORT_TYPES})
    config.OUTPUT_PORTS = {}
    config.__dict__.update(settings)
    changes, clock = [], Clock()
    outputs = BoardOutputs(config, PINS, changes.append, clock, wall=lambda: 5000.0)
    return outputs, changes, clock


def test_knocker_pulse_is_named_and_timed():
    outputs, changes, clock = make(DEMON_KNOCKER_PORTS={2: {"knocker": 7}})
    outputs.pin_written(4, 1)
    clock.now += 0.12
    outputs.pin_written(4, 0)
    assert changes == [
        {"key": "knocker 7", "name": "knocker 7", "kind": "knocker", "port": 2,
         "value": True, "at": 5000.0},
        {"key": "knocker 7", "name": "knocker 7", "kind": "knocker", "port": 2,
         "value": False, "at": 5000.0, "ms": 120.0},
    ]


def test_rewriting_the_same_level_is_not_a_change():
    outputs, changes, _ = make(DEMON_KNOCKER_PORTS={1: {}})
    outputs.pin_written(2, 0)
    outputs.pin_written(2, 1)
    outputs.pin_written(2, 1)
    assert len(changes) == 1


def test_active_low_solenoid_is_on_when_low():
    outputs, changes, _ = make(
        DEMON_KNOCKER_PORTS={1: {"knocker": 1, "solenoid_active_low": True}}
    )
    outputs.pin_written(2, 1)  # the firmware switching it off
    assert changes == []
    outputs.pin_written(2, 0)
    assert changes[0]["value"] is True


@pytest.mark.parametrize("order, written", [("RGB", (1, 2, 3)), ("GRB", (2, 1, 3))])
def test_knocker_led_colour_is_shown_as_red_green_blue(order, written):
    outputs, changes, _ = make(
        DEMON_KNOCKER_PORTS={1: {"knocker": 4, "pixel_color_order": order}}
    )
    outputs.pixels_written(3, [written])
    assert changes[0]["name"] == "knocker 4 LED"
    assert changes[0]["value"] == [1, 2, 3]


def test_locks_are_named_by_their_labels():
    outputs, changes, _ = make(
        LATCH_LOCK_PORTS={5: {"signal_a_lock": 2, "signal_b_lock": 13}}
    )
    outputs.pin_written(11, 1)  # port 5, signal B
    assert changes[0]["name"] == "lock 13"


def test_candle_and_cross_drop_report_signal_a_only():
    outputs, changes, _ = make(
        CANDLE_PORTS={1: {"prop": "candle_1"}},
        CROSS_DROP_PORTS={8: {"prop": "cross_drop"}},
    )
    for pin in (3, 28):  # signal B: sensors
        outputs.pin_written(pin, 1)
    assert changes == []
    outputs.pin_written(2, 1)
    outputs.pin_written(14, 1)
    assert [c["name"] for c in changes] == ["candle_1", "cross_drop"]


def test_named_output_signals_are_listed_from_the_start():
    outputs, changes, _ = make(
        OUTPUT_PORTS={7: {"prop": "door_deadbolts", "signal_a": "door_AB"}}
    )
    view = outputs.view()
    assert view["port 7 a"]["name"] == "door_AB"
    assert view["port 7 b"]["name"] == "door_deadbolts B"


def test_an_unconfigured_port_appears_only_once_driven():
    outputs, changes, _ = make()
    assert "port 4 a" not in outputs.view()
    outputs.pin_written(8, 0)  # set low at boot
    assert "port 4 a" not in outputs.view()
    outputs.pin_written(8, 1)
    assert changes[0]["name"] == "port 4 a (unconfigured)"
    assert outputs.view()["port 4 a"]["value"] is True


def test_input_and_reserved_ports_report_nothing():
    outputs, changes, _ = make(
        RFID_INPUT_PORTS={1: {}}, BOOKSHELF_MATRIX={"column_pins": (4,), "row_pins": ()}
    )
    for pin in (2, 3, 4, 5):
        outputs.pin_written(pin, 1)
    assert changes == []


def test_relay_and_power():
    outputs, changes, _ = make()
    outputs.pin_written(22, 1)
    outputs.pin_written(15, 1)
    assert [c["name"] for c in changes] == ["relay", "switched 5V"]


def test_power_without_control_is_not_listed():
    outputs, _, _ = make(PROP_POWER_CONTROL_ENABLED=False)
    assert "power" not in outputs.view()


def test_every_audio_command_is_reported_even_if_repeated():
    outputs, changes, _ = make()
    outputs.audio_sent(0, "volume", 20)
    outputs.audio_sent(0, "play_track", 3)
    outputs.audio_sent(0, "play_track", 3)
    outputs.audio_sent(0, "stop", 0)
    assert [c["command"] for c in changes] == [
        "volume 20", "play_track 3", "play_track 3", "stop"
    ]
    assert changes[2]["value"] == {"track": 3, "volume": 20}
    assert outputs.view()["audio"]["value"] == {"track": None, "volume": 20}


def test_disabled_audio_reports_nothing():
    outputs, changes, _ = make(DFPLAYER_ENABLED=False)
    outputs.audio_sent(0, "play_track", 1)
    assert changes == [] and "audio" not in outputs.view()


@pytest.mark.parametrize(
    "settings, pixel, number",
    [
        ({"step_count": 12}, 2, "3"),
        ({"step_count": 12}, 14, "3"),
        ({"step_count": 12, "reverse_second_bank": True}, 12, "12"),
        ({"step_count": 12, "second_bank_order": [5] * 12}, 12, "5"),
    ],
)
def test_clock_pixels_become_numbers(settings, pixel, number):
    outputs, changes, _ = make(NEOPIXEL_CHASE_PORTS={8: settings})
    colours = [(0, 0, 0)] * 24
    colours[pixel] = (0, 0, 255)
    outputs.pixels_written(28, colours)
    assert changes[0]["value"] == {number: [0, 0, 255]}


def test_a_strip_reports_pixel_numbers_and_its_length():
    settings = {"prop": "vampire_leds", "pixel_count": 32, "segments": ((1,),)}
    outputs, changes, _ = make(NEOPIXEL_CHASE_PORTS={7: settings})
    colours = [(0, 0, 0)] * 32
    colours[0] = colours[31] = (9, 0, 0)
    outputs.pixels_written(27, colours)
    assert (changes[0]["kind"], changes[0]["count"]) == ("strip", 32)
    assert changes[0]["value"] == {"1": [9, 0, 0], "32": [9, 0, 0]}
    assert outputs.view()["port 7"]["count"] == 32
