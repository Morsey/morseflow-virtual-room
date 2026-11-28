"""What the monitor knows about the room, built only from MQTT (spec 9.4).

Nothing here knows whether the room is real or virtual. Messages that are not as
expected are counted and ignored: a monitor must keep working when a board
misbehaves.
"""

import json
import threading
import time
from collections import deque

# Boards send status every 30 s (spec 4.1).
STALE_AFTER_S = 45
OFFLINE_AFTER_S = 75
EVENT_LOG_LENGTH = 1000
# Recent pulses and commands kept for each board.
ACTIVITY_LENGTH = 8
# Commands that cause something too brief for state to show reliably.
PULSE_COMMANDS = ("latch_lock", "demon_knocker", "demon_led", "sequence", "port")


class Board:
    def __init__(self, expected):
        self.expected = expected  # listed from the firmware configs
        self.heard = False
        self.status = None  # the last status payload
        self.last_heartbeat = None  # when a live "online" status arrived
        self.state = None
        self.audio = {"track": None, "volume": None}
        self.activity = deque(maxlen=ACTIVITY_LENGTH)


class Model:
    def __init__(self, site, room, expected=(), clock=time.monotonic, wall=time.time):
        self.root = ["morseflow", site, room]
        self.clock, self.wall = clock, wall  # replaceable in tests
        self.boards = {board: Board(True) for board in expected}
        self.events = deque(maxlen=EVENT_LOG_LENGTH)  # lost on restart, by design
        self.ignored = 0
        self.connected = False
        self._since = clock()
        self._lock = threading.Lock()

    def reset(self):
        """Forget everything heard, when the monitor moves to another room."""
        with self._lock:
            self.boards = {
                board_id: Board(True)
                for board_id, board in self.boards.items() if board.expected
            }
            self.events.clear()
            self.ignored = 0
            self.connected = False
            self._since = self.clock()

    def set_connected(self, connected):
        with self._lock:
            self.connected = connected
            if connected:
                # Earlier heartbeats say nothing about now.
                self._since = self.clock()
                for board in self.boards.values():
                    board.last_heartbeat = None

    def on_message(self, topic, payload, retained):
        parts = topic.split("/")
        if len(parts) < 5 or parts[:3] != self.root:
            return
        board_id, kind = parts[3], parts[4]
        try:
            data = json.loads(payload) if payload else {}
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except ValueError:
            data = None
        with self._lock:
            if kind == "cmd":
                self._command(board_id, "/".join(parts[5:]), data, retained)
            elif len(parts) != 5 or data is None or not payload:
                self.ignored += 1
            elif kind == "status" and data.get("status") in ("online", "offline"):
                self._status(self._board(board_id), data, retained)
            elif kind == "state" and isinstance(data.get("state"), dict):
                self._board(board_id).state = data["state"]
            elif kind == "event" and isinstance(data.get("data"), dict):
                self._event(board_id, str(data.get("event")), data["data"])
            else:
                self.ignored += 1

    def health(self, board_id):
        with self._lock:
            return self._health(self.boards[board_id])

    def snapshot(self, events=100):
        """Everything the page shows, as plain data."""
        with self._lock:
            now = self.clock()
            boards = {}
            for board_id, board in sorted(self.boards.items()):
                beat = board.last_heartbeat
                boards[board_id] = {
                    "expected": board.expected,
                    "health": self._health(board),
                    "heartbeat_age": None if beat is None else round(now - beat),
                    "status": board.status,
                    "state": board.state,
                    "audio": dict(board.audio),
                    "activity": [
                        {"age": round(now - when, 1), "kind": kind, "text": text}
                        for when, kind, text in reversed(board.activity)
                    ],
                }
            return {
                "connected": self.connected,
                "boards": boards,
                "events": list(self.events)[-events:][::-1],  # newest first
                "ignored": self.ignored,
            }

    def _board(self, board_id):
        if board_id not in self.boards:
            self.boards[board_id] = Board(False)
        board = self.boards[board_id]
        board.heard = True
        return board

    def _health(self, board):
        if not board.heard:
            return "never heard from"
        if board.status and board.status["status"] == "offline":
            return "offline"  # the Last Will
        if board.last_heartbeat is None:
            # Only a saved status, or none: it could be old.
            age, fresh = self.clock() - self._since, "waiting for heartbeat"
        else:
            age, fresh = self.clock() - board.last_heartbeat, "online"
        if age > OFFLINE_AFTER_S:
            return "offline"
        return "stale" if age > STALE_AFTER_S else fresh

    def _status(self, board, data, retained):
        board.status = data
        if data["status"] == "online" and not retained:
            board.last_heartbeat = self.clock()

    def _event(self, board_id, kind, data):
        board = self._board(board_id)
        self.events.append(
            {"time": self.wall(), "board": board_id, "event": kind, "data": data}
        )
        if kind == "latch_lock":
            text = "lock {} pulsed {} ms".format(
                data.get("lock"), data.get("actual_pulse_ms")
            )
            board.activity.append((self.clock(), "latch_lock", text))
        elif kind == "audio" and isinstance(data.get("commands"), dict):
            self._audio(board, data["commands"])

    def _audio(self, board, commands):
        # The firmware never reports playback, so this lasts until a stop or the
        # next track (spec 7.4).
        if "volume" in commands:
            board.audio["volume"] = commands["volume"]
        if "play_track" in commands:
            board.audio["track"] = commands["play_track"]
        if commands.get("stop"):
            board.audio["track"] = None

    def _command(self, board_id, suffix, data, retained):
        """A command someone sent to a board, for showing what it was told."""
        if retained or not suffix:
            return
        # A command alone does not prove the board exists or is alive.
        board = self.boards.get(board_id)
        if board is None or suffix.split("/")[0] not in PULSE_COMMANDS:
            return
        detail = "not valid JSON" if data is None else json.dumps(data)
        board.activity.append(
            (self.clock(), "command", "cmd/{} {}".format(suffix, detail[:200]))
        )
