import json
import shutil
from pathlib import Path

import pytest

from drift.__main__ import main
from drift.scan import load_exclusions, scan

REPO = Path(__file__).resolve().parent.parent
REAL = REPO.parent / "MorseFlow"
EXCLUSIONS = load_exclusions(REPO / "exclusions.yaml")

pytestmark = pytest.mark.skipif(
    not (REAL / "firmware").is_dir(), reason="needs the MorseFlow repo beside this one"
)


def snapshot(folder):
    return {str(p): p.stat().st_mtime_ns for p in sorted(folder.rglob("*"))}


@pytest.fixture
def firmware(tmp_path):
    """A copy of the real firmware that a test may change."""
    copy = tmp_path / "MorseFlow"
    shutil.copytree(REAL / "firmware", copy / "firmware",
                    ignore=shutil.ignore_patterns("__pycache__"))
    return copy


@pytest.fixture
def run(firmware, tmp_path, capsys):
    """Record the copy as supported; then each call runs the check."""
    record = tmp_path / "supported.json"
    options = ["--firmware", str(firmware), "--supported", str(record)]
    assert main(options + ["--accept"]) == 0
    capsys.readouterr()

    def check(*extra):
        code = main(options + list(extra))
        return code, capsys.readouterr().out

    check.record = record
    return check


def edit(firmware, name, old=None, new="", append=""):
    path = firmware / "firmware" / "morseboard" / name
    text = path.read_text()
    if old is not None:
        assert old in text
        text = text.replace(old, new, 1)
    path.write_text(text + append)


def test_the_current_firmware_has_no_drift(capsys):
    """If this fails, MorseFlow has changed: run python -m drift."""
    before = snapshot(REAL / "firmware")
    code = main([])
    assert code == 0, capsys.readouterr().out
    assert snapshot(REAL / "firmware") == before


def test_unchanged_copy(run):
    code, out = run()
    assert code == 0 and "No drift" in out


@pytest.mark.parametrize(
    "name, old, new, append, expected",
    [
        ("config.py", None, "", "\nNEW_THING_MS = 5\n", "new: NEW_THING_MS"),
        ("config.py", None, "", "\nSERVO_PORTS = {}\n", "new: SERVO_PORTS"),
        ("board_configs/mb_001.py", '"prop": "candle_1",',
         '"prop": "candle_1", "flicker": True,', "", "new: CANDLE_PORTS.flicker"),
        ("mqtt_service.py", '"cmd/relay"', '"cmd/servo"', "", "new: cmd/servo"),
        ("mqtt_service.py", '"cmd/relay"', '"cmd/servo"', "", "removed: cmd/relay"),
        ("hardware.py", '("candle", event)', '("smoke", event)', "", "new: smoke"),
        ("hardware.py", '"mode": "candle"', '"mode": "servo"', "", "new: servo"),
        ("hardware.py", 'self.mode = "test_rgb"', 'self.mode = "rainbow"', "",
         "new: rainbow"),
    ],
)
def test_each_kind_of_change(run, firmware, name, old, new, append, expected):
    edit(firmware, name, old, new, append)
    code, out = run()
    assert code == 1
    assert expected in out
    assert "Paste this report" in out


@pytest.mark.parametrize(
    "line, wanted",
    [
        ("from machine import PWM", "machine.PWM"),
        ("from time import sleep_ms", "time.sleep_ms"),
        ("import machine\nmachine.reset()", "machine.reset"),
        ("import bluetooth", "bluetooth"),
        ("import socket\nsocket.setdefaulttimeout(1)", "socket.setdefaulttimeout"),
    ],
)
def test_imports_the_fakes_do_not_cover(run, firmware, line, wanted):
    edit(firmware, "debug.py", append="\n" + line + "\n")
    code, out = run()
    section = out.split("Not covered by the fakes")[1].split("\n\n")[0]
    assert code == 1 and wanted in section.split()


@pytest.mark.parametrize(
    "line", ["from machine import UART", "from time import ticks_ms", "import json"]
)
def test_covered_imports_are_not_called_uncovered(run, firmware, line):
    edit(firmware, "debug.py", append="\n" + line + "\n")
    assert "Not covered" not in run()[1]


def test_uncovered_imports_stay_reported_after_accepting(run, firmware):
    edit(firmware, "debug.py", append="\nfrom machine import PWM\n")
    assert run("--accept")[0] == 0
    code, out = run()
    assert code == 1 and "machine.PWM" in out


def test_board_configs_added_removed_and_changed(run, firmware):
    configs = firmware / "firmware" / "morseboard" / "board_configs"
    (configs / "mb_011.py").write_text('BOARD_ID = "mb-011"\n')
    (configs / "mb_009.py").unlink()
    edit(firmware, "board_configs/mb_001.py", append="\n# rewired\n")
    code, out = run()
    section = out.split("Board configs")[1].split("\n\n")[0]
    assert code == 1
    for line in ("new: mb_011", "removed: mb_009", "changed: mb_001"):
        assert line in section


def test_a_change_inside_existing_code_asks_for_a_behaviour_check(run, firmware):
    edit(firmware, "mqtt_client.py", append="\n# a quiet fix\n")
    code, out = run()
    assert code == 1
    assert "check behaviour" in out and "changed: mqtt_client.py" in out


def test_a_new_firmware_folder(run, firmware):
    (firmware / "firmware" / "pib" / "smoke_machine").mkdir()
    code, out = run()
    assert code == 1 and "new: firmware/pib/smoke_machine" in out


@pytest.mark.parametrize(
    "path",
    ["morseboard/main.py", "morseboard/ethernet.py", "morseboard/vl53l0x.py",
     "morseboard/test_scripts/extra.py", "pib/rfid_reader/extra.py",
     "downloads/extra.py", "morseboard/board_configs/template.py"],
)
def test_excluded_files_are_ignored(run, firmware, path):
    target = firmware / "firmware" / path
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a") as f:
        f.write("\nfrom machine import PWM\nNEW = 1\n")
    code, out = run()
    assert code == 0, out


def test_accept_records_the_change(run, firmware):
    edit(firmware, "config.py", append="\nNEW_THING = 1\n")
    assert run()[0] == 1
    assert run("--accept")[0] == 0
    assert run()[0] == 0


def test_unreadable_file_is_reported_and_not_accepted(run, firmware):
    before = run.record.read_text()
    edit(firmware, "debug.py", append="\ndef (:\n")
    code, out = run()
    assert code == 1 and "cannot read debug.py" in out
    assert run("--accept")[0] == 2
    assert run.record.read_text() == before


def test_never_writes_to_the_firmware(run, firmware, capsys):
    before = snapshot(firmware)
    run()
    run("--accept")
    assert snapshot(firmware) == before
    inside = firmware / "supported.json"
    assert main(["--firmware", str(firmware), "--supported", str(inside),
                 "--accept"]) == 2
    assert not inside.exists()


@pytest.mark.parametrize("missing", ["firmware", "record", "exclusions"])
def test_cannot_run(tmp_path, firmware, missing, capsys):
    options = {
        "firmware": ["--firmware", str(tmp_path / "nowhere")],
        "record": ["--firmware", str(firmware), "--supported", str(tmp_path / "no")],
        "exclusions": ["--exclusions", str(tmp_path / "no")],
    }[missing]
    assert main(options) == 2
    assert "could not run" in capsys.readouterr().err


def test_what_is_found_in_the_current_firmware():
    found, uncovered, problems = scan(REAL, EXCLUSIONS)
    assert uncovered == [] and problems == []
    assert found["events"] == ["audio", "bookshelf", "candle", "doorknob",
                               "latch_lock", "rfid", "switch", "tof"]
    assert {"cmd/power", "cmd/port/", "cmd/doorknob/config"} <= set(found["commands"])
    assert {"rfid_input", "latch_locks", "reserved", "test_flash"} <= set(found["modes"])
    assert len(found["boards"]) == 10
