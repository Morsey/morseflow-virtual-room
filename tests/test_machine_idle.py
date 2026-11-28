import time

from machine import idle


def test_idle_sleeps_once_for_one_millisecond(monkeypatch):
    sleeps = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    idle()
    assert sleeps == [0.001]
