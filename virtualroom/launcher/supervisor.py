"""Runs the board processes: starts, labels, watches and stops them."""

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


def supervise(boards, env, links=None):
    """Run until told to stop (KeyboardInterrupt) or until every board has ended.

    ``boards`` is a list of (label, command, working directory). ``links`` maps
    a label to the BoardLink for its sim commands. Returns 1 if any board
    stopped by itself, otherwise 0.
    """
    running, relays, failed = {}, [], []
    try:
        for label, command, work_dir in boards:
            link = (links or {}).get(label)
            running[label] = subprocess.Popen(
                command + (link.child_args() if link else []),
                pass_fds=link.child_fds if link else (),
                cwd=work_dir, env=env, text=True, errors="replace",
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
            if link:
                link.started()
            relays.append(_relay(label, running[label]))
        while running:
            time.sleep(0.2)
            _report_ended(running, failed)
    except KeyboardInterrupt:
        _stop(running)
    finally:
        # Whatever went wrong, never leave a board running on its own.
        for process in running.values():
            if process.poll() is None:
                process.kill()
                process.wait()
        for relay in relays:
            relay.join(timeout=STOP_TIMEOUT_S)
    return 1 if failed else 0


def _relay(label, process):
    """Copy a board's output to ours, one labelled line at a time."""

    def copy():
        for line in process.stdout:
            say(label, line.rstrip("\n"))

    thread = threading.Thread(target=copy, daemon=True)
    thread.start()
    return thread


def _report_ended(running, failed):
    # A crashed board is not restarted; the others carry on.
    for label, process in list(running.items()):
        code = process.poll()
        if code is not None:
            del running[label]
            failed.append(label)
            say("launcher", "{} stopped unexpectedly (exit code {})".format(label, code))


def _stop(running):
    say("launcher", "stopping {} board(s)".format(len(running)))
    _wait(running, OWN_STOP_TIMEOUT_S)
    for process in running.values():
        if process.poll() is None:
            process.send_signal(signal.SIGINT)
    _wait(running, STOP_TIMEOUT_S)


def _wait(running, seconds):
    """Wait up to ``seconds`` in total, not per board."""
    deadline = time.monotonic() + seconds
    for process in running.values():
        try:
            process.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
