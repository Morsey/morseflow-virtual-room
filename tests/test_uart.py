import pytest

from machine import UART, Pin
from sim_uart import reset_uart, sim_audio

PLAY, VOLUME, STOP = 0x03, 0x06, 0x16


def frame(command, parameter=0):
    """Build a frame the same way as the firmware's dfplayer.py."""
    data = [0x7E, 0xFF, 0x06, command, 0x00, parameter >> 8, parameter & 0xFF]
    checksum = -sum(data[1:7])
    data += [(checksum >> 8) & 0xFF, checksum & 0xFF, 0xEF]
    return bytes(data)


@pytest.fixture
def uart():
    return UART(0, baudrate=9600, tx=Pin(0), rx=Pin(1))


def test_nothing_known_at_start():
    audio = sim_audio(0)
    assert (audio.frames, audio.volume, audio.track) == ([], None, None)


def test_write_records_the_frame_and_returns_its_length(uart):
    assert uart.write(frame(STOP)) == 10
    assert sim_audio(0).frames == [frame(STOP)]


@pytest.mark.parametrize("volume", [0, 20, 30])
def test_volume(uart, volume):
    uart.write(frame(VOLUME, volume))
    assert sim_audio(0).volume == volume


@pytest.mark.parametrize("track", [1, 255, 256, 2999])
def test_play_track(uart, track):
    uart.write(frame(PLAY, track))
    assert sim_audio(0).track == track


def test_new_track_replaces_the_old(uart):
    uart.write(frame(PLAY, 1))
    uart.write(frame(PLAY, 2))
    assert sim_audio(0).track == 2


def test_stop_clears_the_track_and_keeps_the_volume(uart):
    uart.write(frame(VOLUME, 10))
    uart.write(frame(PLAY, 3))
    uart.write(frame(STOP))
    assert (sim_audio(0).track, sim_audio(0).volume) == (None, 10)


def corrupted(position, value):
    data = bytearray(frame(PLAY, 5))
    data[position] = value
    return bytes(data)


@pytest.mark.parametrize(
    "bad",
    [
        b"hello",
        frame(PLAY, 5)[:-1],
        corrupted(0, 0x00),  # wrong start byte
        corrupted(9, 0x00),  # wrong end byte
        corrupted(8, 0x00),  # wrong checksum
    ],
)
def test_malformed_frames_are_recorded_but_ignored(uart, bad):
    uart.write(bad)
    assert sim_audio(0).frames == [bad]
    assert sim_audio(0).track is None


def test_uarts_are_separate(uart):
    uart.write(frame(PLAY, 1))
    assert sim_audio(1).track is None


def test_reset(uart):
    uart.write(frame(PLAY, 1))
    reset_uart()
    assert sim_audio(0).frames == []
    assert sim_audio(0).track is None
