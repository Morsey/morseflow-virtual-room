"""Starting and stopping the virtual room's programs in the background.

Only processes started from here are ever stopped. Each is recorded with its
start time and command, so that a process ID later reused by something else is
not mistaken for ours.
"""

import json
import os
import signal
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

READY_TIMEOUT_S = 15
# A part with no web page counts as started if it is still running after this.
SETTLE_S = 2
# The launcher needs a few seconds to stop all its boards.
STOP_TIMEOUT_S = 15


@dataclass
class Part:
    name: str
    title: str
    args: list  # what follows "python"
    port: int = None  # of its web page, if it has one
    needs_broker: bool = False
    # Arguments that identify a copy started some other way.
    signature: tuple = ()

    @property
    def address(self):
        return "http://127.0.0.1:{}".format(self.port) if self.port else None


class Failed(Exception):
    pass


def listening(port):
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def processes():
    """{process ID: (start time, command)} for everything running."""
    listing = subprocess.run(
        ["ps", "-axww", "-o", "pid=,lstart=,command="], capture_output=True,
        text=True, check=True, env=dict(os.environ, LC_ALL="C"),
    ).stdout
    found = {}
    for line in listing.splitlines():
        words = line.split()
        # The start time is five words, such as "Sun Nov 29 09:00:00 2026".
        if len(words) > 6:
            found[int(words[0])] = (" ".join(words[1:6]), " ".join(words[6:]))
    return found


class Room:
    def __init__(self, parts, run_dir, python, cwd):
        self.parts = {part.name: part for part in parts}
        self.run_dir, self.python, self.cwd = Path(run_dir), str(python), str(cwd)

    def log_path(self, name):
        return self.run_dir / "{}.log".format(name)

    def running(self, name):
        """The process ID if the copy we started is still running, else None."""
        try:
            record = json.loads(self._record(name).read_text())
            pid, seen = record["pid"], [record["started"], record["command"]]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return pid if list(processes().get(pid, ())) == seen else None

    def started_elsewhere(self, name):
        """Process IDs of copies that were not started from here."""
        part, ours = self.parts[name], self.running(name)
        wanted = list(part.signature)
        if not wanted:
            return []
        found = []
        for pid, (_started, command) in processes().items():
            words = command.split()
            matches = any(words[i:i + len(wanted)] == wanted
                          for i in range(len(words)))
            # Only a Python program, not a shell whose text mentions it.
            if matches and pid != ours and "python" in words[0].lower():
                found.append(pid)
        return found

    def start(self, name):
        """Start one part and wait until it is ready. Returns its process ID."""
        part = self.parts[name]
        others = self.started_elsewhere(name)
        if others:
            raise Failed("already running, started some other way (process {}). "
                         "Stop that first.".format(", ".join(map(str, others))))
        if part.port and listening(part.port):
            raise Failed("port {} is already in use".format(part.port))
        self.run_dir.mkdir(parents=True, exist_ok=True)
        with self.log_path(name).open("w") as log:
            process = subprocess.Popen(
                [self.python, *part.args], cwd=self.cwd, stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT,
                # Its own session: closing this terminal does not stop it.
                start_new_session=True,
                env=dict(os.environ, PYTHONUNBUFFERED="1"),
            )
        self._wait_until_ready(part, process)
        started, command = processes()[process.pid]
        self._record(name).write_text(json.dumps(
            {"pid": process.pid, "started": started, "command": command}))
        return process.pid

    def stop(self, name):
        """Stop our copy. Returns False if it was not running."""
        pid = self.running(name)
        if pid is None:
            self._record(name).unlink(missing_ok=True)
            return False
        os.kill(pid, signal.SIGTERM)  # each program shuts down tidily on this
        end = time.monotonic() + STOP_TIMEOUT_S
        while self.running(name) == pid and time.monotonic() < end:
            time.sleep(0.1)
        if self.running(name) == pid:
            # The whole group, so that no board is left behind.
            os.killpg(pid, signal.SIGKILL)
        self._record(name).unlink(missing_ok=True)
        return True

    def _wait_until_ready(self, part, process):
        began = time.monotonic()
        while process.poll() is None:
            waited = time.monotonic() - began
            if listening(part.port) if part.port else waited >= SETTLE_S:
                return
            if waited > READY_TIMEOUT_S:
                os.killpg(process.pid, signal.SIGKILL)
                raise Failed("did not become ready:\n" + self._log_tail(part.name))
            time.sleep(0.1)
        raise Failed("stopped straight away:\n" + self._log_tail(part.name))

    def _log_tail(self, name, lines=8):
        text = self.log_path(name).read_text(errors="replace")
        return "\n".join("    " + line for line in text.splitlines()[-lines:])

    def _record(self, name):
        return self.run_dir / "{}.json".format(name)
