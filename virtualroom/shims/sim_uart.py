"""Fake ``machine.UART``, used by the firmware only for DFPlayer audio (spec 2).

Import ``UART`` through ``machine``, as the firmware does. No sound is played:
the simulator just reads back what was asked for.
"""

# DFPlayer command bytes, as in the firmware's dfplayer.py.
_PLAY_TRACK = 0x03
_SET_VOLUME = 0x06
_STOP = 0x16

_audio = {}  # one _AudioState per UART id
_watcher = None  # told each command understood
_NAMES = {_PLAY_TRACK: "play_track", _SET_VOLUME: "volume", _STOP: "stop"}


def sim_watch_audio(watcher):
    """Simulator only: call ``watcher(uart_id, name, parameter)`` per command.

    ``name`` is "play_track", "volume" or "stop".
    """
    global _watcher
    _watcher = watcher


class _AudioState:
    def __init__(self, uart_id):
        self.uart_id = uart_id
        self.frames = []  # everything written, including anything not understood
        self.volume = None  # unknown until the firmware sets it
        self.track = None  # requested track; None means nothing is "playing"

    def receive(self, frame):
        self.frames.append(frame)
        if not _is_dfplayer_frame(frame):
            return
        command = frame[3]
        parameter = (frame[5] << 8) | frame[6]
        if command == _PLAY_TRACK:
            self.track = parameter
        elif command == _SET_VOLUME:
            self.volume = parameter
        elif command == _STOP:
            self.track = None
        if _watcher and command in _NAMES:
            _watcher(self.uart_id, _NAMES[command], parameter)


def _is_dfplayer_frame(frame):
    """10 bytes: 7E FF 06 command 00 param param checksum checksum EF."""
    if len(frame) != 10 or frame[:3] != b"\x7e\xff\x06" or frame[9] != 0xEF:
        return False
    checksum = -sum(frame[1:7]) & 0xFFFF
    return checksum == (frame[7] << 8) | frame[8]


class UART:
    def __init__(self, id, baudrate, *, tx, rx):
        self.id = id
        self.baudrate = baudrate
        self.tx = tx
        self.rx = rx

    def write(self, data):
        sim_audio(self.id).receive(bytes(data))
        return len(data)


def sim_audio(uart_id=0):
    """Simulator only: what has been sent to the audio player on this UART."""
    if uart_id not in _audio:
        _audio[uart_id] = _AudioState(uart_id)
    return _audio[uart_id]


def reset_uart():
    """Simulator only: forget all audio state."""
    _audio.clear()
    sim_watch_audio(None)
