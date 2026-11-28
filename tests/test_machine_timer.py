import threading
import time

import pytest

from machine import Timer

# Waits end as soon as the timer fires; the long limit only matters on failure.
LIMIT_S = 2
# How long to watch for a callback that should never happen.
QUIET_S = 0.1


class Recorder:
    """A timer callback that remembers who called it."""

    def __init__(self):
        self.calls = []
        self.fired = threading.Event()

    def __call__(self, timer):
        self.calls.append(timer)
        self.fired.set()


def start(timer, callback, period=10):
    timer.init(period=period, mode=Timer.ONE_SHOT, callback=callback, hard=True)


def test_fires_once_with_the_timer_as_argument():
    timer, recorder = Timer(-1), Recorder()
    start(timer, recorder)
    assert recorder.fired.wait(LIMIT_S)
    time.sleep(QUIET_S)
    assert recorder.calls == [timer]


def test_does_not_fire_early():
    recorder = Recorder()
    began = time.monotonic()
    start(Timer(-1), recorder, period=50)
    assert recorder.fired.wait(LIMIT_S)
    # 1 ms of slack for differences between clocks.
    assert time.monotonic() - began >= 0.049


def test_deinit_cancels():
    timer, recorder = Timer(-1), Recorder()
    start(timer, recorder, period=20)
    timer.deinit()
    assert not recorder.fired.wait(QUIET_S)


def test_deinit_before_init_is_harmless():
    timer = Timer(-1)
    timer.deinit()
    timer.deinit()


def test_deinit_cancels_a_callback_that_is_about_to_run():
    timer, recorder = Timer(-1), Recorder()
    # Holding the lock keeps the woken timer thread waiting just before the
    # callback, which is the moment cancel() alone cannot stop it.
    with timer._lock:
        start(timer, recorder, period=1)
        time.sleep(QUIET_S)
        timer.deinit()
    assert not recorder.fired.wait(QUIET_S)


def test_init_again_replaces_the_pending_callback():
    timer, old, new = Timer(-1), Recorder(), Recorder()
    start(timer, old, period=20)
    start(timer, new, period=20)
    assert new.fired.wait(LIMIT_S)
    assert not old.fired.wait(QUIET_S)


def test_callback_can_restart_its_own_timer():
    second = Recorder()
    timer = Timer(-1)
    start(timer, lambda t: start(t, second))
    assert second.fired.wait(LIMIT_S)


def test_timers_are_independent():
    first, second = Recorder(), Recorder()
    cancelled, running = Timer(-1), Timer(-1)
    start(cancelled, first, period=20)
    start(running, second, period=20)
    cancelled.deinit()
    assert second.fired.wait(LIMIT_S)
    assert not first.fired.wait(QUIET_S)


def test_other_modes_are_rejected():
    with pytest.raises(ValueError):
        Timer(-1).init(period=10, mode=1, callback=Recorder())
