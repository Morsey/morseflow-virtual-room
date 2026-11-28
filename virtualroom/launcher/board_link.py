"""The two private pipes between the launcher and one board process.

Sim commands go down one, and the board's replies come back up the other. This
keeps them out of the firmware's own output and MQTT connection.
"""

import json
import os
import threading


class BoardLink:
    def __init__(self, on_reply):
        """``on_reply`` is called, on a separate thread, with each reply."""
        self._on_reply = on_reply
        board_reads, we_write = os.pipe()
        we_read, board_writes = os.pipe()
        self.child_fds = (board_reads, board_writes)
        self._commands = os.fdopen(we_write, "w")
        self._replies = os.fdopen(we_read, "r")
        self._lock = threading.Lock()

    def child_args(self):
        return ["--sim-fds"] + [str(fd) for fd in self.child_fds]

    def started(self):
        """Call once the board process exists and holds its ends of the pipes."""
        # Closing our copies means each side notices when the other has gone.
        for fd in self.child_fds:
            os.close(fd)
        threading.Thread(target=self._read, daemon=True).start()

    def send(self, command):
        """Returns False if the board is no longer there to receive it."""
        with self._lock:
            try:
                self._commands.write(json.dumps(command) + "\n")
                self._commands.flush()
            except (OSError, ValueError):  # broken or closed pipe
                return False
        return True

    def close(self):
        with self._lock:
            try:
                self._commands.close()
            except OSError:
                pass

    def _read(self):
        with self._replies:
            for line in self._replies:
                self._on_reply(json.loads(line))
