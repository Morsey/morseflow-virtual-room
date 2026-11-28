"""Checks that the real firmware reacts correctly to the simulated inputs."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FIRMWARE = REPO.parent / "MorseFlow" / "firmware" / "morseboard"
BOARDS = sorted(p.stem for p in FIRMWARE.glob("board_configs/mb_*.py"))

pytestmark = pytest.mark.skipif(not BOARDS, reason="needs the MorseFlow repo beside this one")


@pytest.mark.parametrize("board", BOARDS)
def test_firmware_sees_defaults_and_changes(board, tmp_path):
    result = subprocess.run(
        [sys.executable, "-B", str(REPO / "tests" / "firmware_probe.py"), board, str(FIRMWARE)],
        cwd=tmp_path,  # the firmware may write files where it runs
        env=dict(os.environ, PYTHONPATH=str(REPO)),
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-3000:]
    assert "ok:" in result.stdout
