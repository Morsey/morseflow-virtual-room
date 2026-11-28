import time

import pytest

import time_shim
from time_shim import TICKS_PERIOD, ticks_add, ticks_diff, ticks_ms, ticks_us


def test_install_adds_functions_to_time():
    time_shim.install()
    from time import ticks_add, ticks_diff, ticks_ms, ticks_us

    assert ticks_add is time_shim.ticks_add
    assert ticks_diff is time_shim.ticks_diff
    assert ticks_ms is time_shim.ticks_ms
    assert ticks_us is time_shim.ticks_us


def test_add_and_diff():
    assert ticks_add(100, 50) == 150
    assert ticks_add(100, -50) == 50
    assert ticks_diff(150, 100) == 50
    assert ticks_diff(100, 150) == -50
    assert ticks_diff(100, 100) == 0


def test_add_wraps_both_ways():
    assert ticks_add(TICKS_PERIOD - 10, 25) == 15
    assert ticks_add(15, -25) == TICKS_PERIOD - 10


def test_diff_across_the_wrap():
    before = TICKS_PERIOD - 10
    after = 15
    assert ticks_diff(after, before) == 25
    assert ticks_diff(before, after) == -25


@pytest.mark.parametrize(
    "function, ns_per_tick", [(ticks_ms, 1_000_000), (ticks_us, 1_000)]
)
def test_ticks_advance_and_wrap(monkeypatch, function, ns_per_tick):
    # A fake clock, five ticks short of the wrap, avoids sleeping in the test.
    now_ns = [(TICKS_PERIOD - 5) * ns_per_tick]
    monkeypatch.setattr(time, "monotonic_ns", lambda: now_ns[0])
    start = function()
    assert start == TICKS_PERIOD - 5

    now_ns[0] += 20 * ns_per_tick
    end = function()
    assert end == 15
    assert ticks_diff(end, start) == 20
