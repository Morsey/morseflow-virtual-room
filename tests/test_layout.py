import types
from pathlib import Path

import pytest

from panel.layouts import load_layouts
from virtualroom.launcher.layout import board_layout

PORT_PINS = ((2, 3), (4, 5), (6, 7), (8, 9), (10, 11), (12, 26), (13, 27), (14, 28))
FIRMWARE = Path(__file__).resolve().parent.parent.parent / "MorseFlow/firmware/morseboard"
needs_firmware = pytest.mark.skipif(
    not FIRMWARE.is_dir(), reason="needs the MorseFlow repo beside this one"
)


def test_controls_for_each_input_type():
    config = types.SimpleNamespace(
        RFID_INPUT_PORTS={1: {"prop": "seal"}},
        SWITCH_INPUT_PORTS={2: {"prop": "symbols", "sensor": 2}},
        DUAL_SWITCH_INPUT_PORTS={3: {"a": {"prop": "cord", "sensor": "cord"},
                                     "b": {"prop": "delay", "sensor": "sw"}}},
        CANDLE_PORTS={4: {}},
        TOF_PORTS={5: {"prop": "door", "sensor": "BC"}},
        CROSS_DROP_PORTS={6: {"prop": "cross"}},
        LATCH_LOCK_PORTS={7: {}},
    )
    layout = board_layout(config, PORT_PINS)
    assert [(i["port"], i["type"], i.get("signal"), i["label"]) for i in layout["inputs"]] == [
        (1, "rfid_input", None, "seal"),
        (2, "switch_input", None, "symbols"),
        (3, "dual_switch_input", "a", "cord"),
        (3, "dual_switch_input", "b", "delay (sw)"),
        (4, "candle", None, ""),
        (5, "tof", None, "door (BC)"),
        (6, "cross_drop", None, "cross"),
    ]
    assert layout["stuck_ports"] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert layout["books"] is False and layout["dial"] is None


def test_bookshelf_and_dial():
    config = types.SimpleNamespace(
        BOOKSHELF_MATRIX={"prop": "bookshelf"},
        DOORKNOB_PUZZLE={"clockwise_sign": -1},
    )
    layout = board_layout(config, PORT_PINS)
    assert layout["books"] is True
    assert layout["dial"] == {"clockwise_sign": -1}
    assert layout["stuck_ports"] == [6, 7, 8]
    assert layout["inputs"] == []


@needs_firmware
def test_every_real_board_has_a_layout():
    before = sorted(FIRMWARE.rglob("*"))
    layouts = load_layouts(FIRMWARE, 1883)
    assert sorted(layouts) == ["mb-{:03d}".format(n) for n in range(1, 11)]
    assert layouts["mb-006"]["books"] and layouts["mb-006"]["dial"]
    kinds = [i["type"] for i in layouts["mb-001"]["inputs"]]
    assert kinds.count("candle") == 2 and kinds.count("rfid_input") == 5
    assert layouts["mb-005"]["inputs"] == []
    assert (layouts["mb-001"]["site"], layouts["mb-001"]["room"]) == ("prodigy", "cmcm")
    assert sorted(FIRMWARE.rglob("*")) == before
