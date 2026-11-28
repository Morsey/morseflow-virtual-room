"""Runs the board processes: starts, labels, watches and stops them."""

import queue
import signal
import subprocess
import threading
import time

# How long boards get to stop before they are stopped more firmly.
STOP_TIMEOUT_S = 2
# Time for a terminal's Ctrl-C, which also reaches the boards, to take effect.
OWN_STOP_TIMEOUT_S = 0.5

_print_lock = threading.Lock()


def say(label, text):
    # The lock keeps lines from different boards from being mixed together.
    with _print_lock:
        print("{} | {}".format(label, text), flush=True)


class ControlError(ValueError):
    """A board cannot be started or stopped as asked."""


class NoHooks:
    """What the supervisor tells the sim channel; this version ignores it all."""

    def new_link(self, label):
        return None  # no sim command pipes

    def board_stopped(self, label):
        pass

    def status_changed(self, status):
        pass

    def log(self, label, message):
        pass


class Supervisor:
    """Only the thread in run() starts or stops processes. Others use submit()."""

    def __init__(self, specs, env, hooks=None):
        """``specs`` maps each board's label to (command, working directory)."""
        self.specs = dict(specs)
        self.env = env
        self.hooks = hooks or NoHooks()
        self.any_failed = False
        self._running = {}
        self._relays = {}
        self._exit_codes = {}  # only for boards that stopped unexpectedly
        self._faults = {}  # "crash" or "power", set on purpose (spec 9.2)
        self._requests = queue.Queue()

    def run(self, labels):
        """Start these boards and carry on until told to stop (KeyboardInterrupt).

        Returns 1 if any board ever stopped by itself, otherwise 0.
        """
        try:
            for label in labels:
                self.start(label)
            self._publish_status()
            while True:
                try:
                    self._requests.get(timeout=0.2)()
                except queue.Empty:
                    pass
                self._report_ended()
        except KeyboardInterrupt:
            self._stop_all()
        finally:
            # Whatever went wrong, never leave a board running on its own.
            for process in self._running.values():
                if process.poll() is None:
                    process.kill()
                    process.wait()
            for relay in self._relays.values():
                relay.join(timeout=STOP_TIMEOUT_S)
        return 1 if self.any_failed else 0

    def submit(self, request):
        """Ask for ``request()`` to be called on the run() thread."""
        self._requests.put(request)

    def set_specs(self, specs):
        """Replace the list of boards that can be started."""
        self.specs = dict(specs)
        self._publish_status()

    def status(self):
        """Every board that can be started, plus any still running."""
        result = {}
        for label in sorted(set(self.specs) | set(self._running)):
            result[label] = {"running": label in self._running}
            if label in self._exit_codes:
                result[label]["exit_code"] = self._exit_codes[label]
            if label in self._faults:
                result[label]["fault"] = self._faults[label]
        return result

    def start(self, label):
        if label not in self.specs:
            raise ControlError("no board {}".format(label))
        if label in self._running:
            raise ControlError("{} is already running".format(label))
        command, work_dir = self.specs[label]
        # A new pipe every time: the last one closed with the old process.
        link = self.hooks.new_link(label)
        try:
            # The firmware writes files here, such as doorknob_config.json.
            work_dir.mkdir(parents=True, exist_ok=True)
            self._running[label] = subprocess.Popen(
                command + (link.child_args() if link else []),
                pass_fds=link.child_fds if link else (),
                cwd=work_dir, env=self.env, text=True, errors="replace",
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
        except OSError as exc:
            self.hooks.board_stopped(label)
            raise ControlError("could not start {}: {}".format(label, exc))
        if link:
            link.started()
        self._relays[label] = _relay(label, self._running[label])
        self._exit_codes.pop(label, None)
        self._faults.pop(label, None)
        self._publish_status()

    def stop(self, label):
        if label not in self._running:
            raise ControlError("{} is not running".format(label))
        process = self._running[label]
        # A frozen board cannot respond to a polite request.
        if self._faults.pop(label, None) != "power":
            process.send_signal(signal.SIGINT)
            _wait([process], STOP_TIMEOUT_S)
        if process.poll() is None:
            process.kill()
            process.wait()
        self._forget(label)

    def restart(self, label):
        if label not in self.specs:  # check before stopping anything
            raise ControlError("no board {}".format(label))
        if label in self._running:
            self.stop(label)
        self.start(label)

    def set_fault(self, label, mode, enabled):
        """Crash or power fault on or off (spec 2.2 and 9.2).

        "crash" kills the board, so the broker sends its Last Will at once.
        "power" freezes it with its connection open, so the Last Will follows
        only when the keepalive runs out.
        """
        if not enabled:
            self._end_fault(label, mode)
            return
        if label not in self._running:
            raise ControlError("{} is not running".format(label))
        if self._faults.get(label) == mode:
            raise ControlError("{} already has a {} fault".format(label, mode))
        process = self._running[label]
        self._faults[label] = mode
        if mode == "power":
            process.send_signal(signal.SIGSTOP)
            self._publish_status()
        else:
            process.kill()
            process.wait()
            self._forget(label)  # on purpose, so not counted as a failure

    def _end_fault(self, label, mode):
        if self._faults.get(label) != mode:
            raise ControlError("{} has no {} fault".format(label, mode))
        if mode == "crash":
            self.start(label)
            return
        # Carries on where it left off, as if a cable had been plugged back in.
        self._running[label].send_signal(signal.SIGCONT)
        del self._faults[label]
        self._publish_status()

    def _forget(self, label):
        """Tidy up after a board process that has ended."""
        del self._running[label]
        self._relays.pop(label).join(timeout=STOP_TIMEOUT_S)
        self.hooks.board_stopped(label)
        self._publish_status()

    def _report_ended(self):
        # A crashed board is not restarted by itself; the others carry on.
        for label, process in list(self._running.items()):
            code = process.poll()
            if code is not None:
                self.any_failed = True
                self._exit_codes[label] = code
                self._faults.pop(label, None)
                self._forget(label)
                message = "{} stopped unexpectedly (exit code {})".format(label, code)
                say("launcher", message)
                self.hooks.log(label, message)

    def _publish_status(self):
        self.hooks.status_changed(self.status())

    def _stop_all(self):
        say("launcher", "stopping {} board(s)".format(len(self._running)))
        for label, process in self._running.items():
            if self._faults.get(label) == "power":
                process.kill()  # frozen, so it cannot stop by itself
        processes = list(self._running.values())
        _wait(processes, OWN_STOP_TIMEOUT_S)
        for process in processes:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
        _wait(processes, STOP_TIMEOUT_S)


def _relay(label, process):
    """Copy a board's output to ours, one labelled line at a time."""

    def copy():
        for line in process.stdout:
            say(label, line.rstrip("\n"))

    thread = threading.Thread(target=copy, daemon=True)
    thread.start()
    return thread


def _wait(processes, seconds):
    """Wait up to ``seconds`` in total, not per board."""
    deadline = time.monotonic() + seconds
    for process in processes:
        try:
            process.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
