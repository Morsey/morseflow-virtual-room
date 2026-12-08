from panel.firing_log import LENGTH, FiringLog


def change(value, at=0.0, key="knocker 1", kind="knocker", **extra):
    return dict(key=key, kind=kind, value=value, at=at, **extra)


def clock(number, at):
    value = {str(number): [0, 0, 255]} if number else {}
    return change(value, at, key="port 8", kind="clock")


def test_a_short_pulse_is_one_entry_at_its_start_time():
    log = FiringLog()
    log.add("mb-002", change(True, at=10.0))
    first = log.entries[0]
    log.add("mb-002", change(False, at=10.12, ms=120.0))
    (entry,) = log.entries
    assert (entry["board"], entry["value"], entry["at"]) == ("mb-002", True, 10.0)
    assert entry["pulse_ms"] == 120.0
    assert "pulse_ms" not in first  # an earlier snapshot is not altered


def test_a_long_hold_ends_with_its_own_entry():
    log = FiringLog()
    log.add("mb-004", change(True))
    log.add("mb-004", change(False, at=60.0, ms=60000.0))
    assert [e["value"] for e in log.entries] == [True, False]


def test_pulses_on_other_boards_and_outputs_do_not_mix():
    log = FiringLog()
    log.add("mb-001", change(True))
    log.add("mb-002", change(True))
    log.add("mb-001", change(False, ms=5.0))
    assert [e.get("pulse_ms") for e in log.entries] == [5.0, None]


def test_off_without_a_logged_on_is_kept():
    log = FiringLog()
    log.add("mb-001", change(False, ms=5.0))
    assert len(log.entries) == 1


def test_other_changes_are_each_logged():
    log = FiringLog()
    for _ in range(3):
        log.add("mb-007", change({"track": 3}, key="audio", kind="audio"))
    assert len(log.entries) == 3


def test_a_repeating_clock_pattern_folds_into_one_entry():
    log = FiringLog()
    for step in range(30):  # the chase: 1, 2, 3, 1, 2, 3 ...
        log.add("mb-004", clock(step % 3 + 1, at=step * 0.33))
    assert [e.get("repeats") for e in log.entries] == [None, None, None, 27]
    assert list(log.entries[-1]["value"]) == ["3"]  # the latest picture


def test_the_folded_entry_stays_newest_among_other_firings():
    log = FiringLog()
    for step, number in enumerate((1, 0, 1)):
        log.add("mb-004", clock(number, at=step * 0.5))
    log.add("mb-001", change(True, at=1.2))
    log.add("mb-004", clock(0, at=1.5))
    assert [e["board"] for e in log.entries] == ["mb-004", "mb-004", "mb-001", "mb-004"]
    assert log.entries[-1]["repeats"] == 2


def test_a_new_picture_or_a_pause_is_logged_afresh():
    log = FiringLog()
    for number, at in ((1, 0), (0, 1), (1, 1.5), (5, 2), (1, 10)):
        log.add("mb-004", clock(number, at))
    assert [e.get("repeats") for e in log.entries] == [None, None, 1, None, None]


def test_only_the_newest_are_kept_and_clear_empties_it():
    log = FiringLog()
    log.add("mb-001", change(True, key="relay"))
    for number in range(LENGTH):
        log.add("mb-001", change(number, key="other"))
    log.add("mb-001", change(False, key="relay", ms=1.0))  # its "on" has gone
    assert len(log.entries) == LENGTH and log.entries[-1]["value"] is False
    before = log.version
    log.clear()
    assert not log.entries and log.version > before


def strip(shade, at):
    value = {"1": [shade, 0, 0]} if shade else {}
    return change(value, at, key="port 7", kind="strip", count=32)


def test_an_animation_stays_on_one_line_and_its_end_is_shown():
    log = FiringLog()
    for step in range(100):  # 4 seconds of 40 ms frames
        log.add("mb-007", strip(step % 200 + 1, at=step * 0.04))
    log.add("mb-007", strip(0, at=4.0))
    running, off = log.entries
    assert running["frames"] == 100 and off["value"] == {}


def test_separate_strip_commands_are_logged_separately():
    log = FiringLog()
    for shade, at in ((1, 0), (2, 5), (3, 10)):
        log.add("mb-007", strip(shade, at))
    assert len(log.entries) == 3
