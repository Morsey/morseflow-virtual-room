"""One virtual board: prepares the fakes, then runs the real firmware.

Started by the launcher, in the board's own working directory.
"""

import argparse
import gc
import importlib
import os
import queue
import signal
import sys
import threading
from pathlib import Path

from virtualroom.launcher.board_loader import load_board_config
from virtualroom.launcher.guard import BROKER_HOST, check_broker
from virtualroom.launcher.sim_commands import serve

SHIMS = Path(__file__).resolve().parent.parent / "shims"
# Modules that must come from the shims, never from the firmware or elsewhere.
SHADOWED = ("machine", "neopixel", "vl53l0x", "ethernet")


def prepare(board, firmware_dir, port):
    """Set everything up. Returns the firmware's ``app`` and the board's inputs."""
    # Checked again here, so running this file directly is guarded too.
    check_broker(BROKER_HOST, port)
    # The firmware repo is read-only: do not leave __pycache__ folders in it.
    sys.dont_write_bytecode = True
    # Shims first, so they win over firmware files with the same name.
    sys.path[:0] = [str(SHIMS), str(firmware_dir)]

    import time_shim

    time_shim.install()  # before any firmware imports the tick functions
    # Takes priority over the firmware folder's own board_config.py.
    sys.modules["board_config"] = load_board_config(firmware_dir, board, port)

    import mqtt_client
    import socket_shim

    socket_shim.install(mqtt_client)
    import app
    import config

    _check_setup(config, mqtt_client, socket_shim)
    import pins
    from virtualroom.launcher.inputs import BoardInputs

    # Before app.main(), so ports see these levels from their first reading.
    inputs = BoardInputs(config, pins.PORT_PINS)
    inputs.apply_defaults()
    # The firmware runs gc.collect() on every pass of its loop, which is slow on
    # a Mac (about half a processor core per board). Freezing what is loaded so
    # far leaves those objects out of later collections, which are then cheap.
    gc.freeze()
    return app, inputs


def _check_setup(config, mqtt_client, socket_shim):
    """Stop before the firmware runs if any safeguard did not take effect."""
    if config.MQTT_HOST != BROKER_HOST:
        raise RuntimeError("MQTT_HOST is {!r}".format(config.MQTT_HOST))
    if mqtt_client.socket is not socket_shim:
        raise RuntimeError("MQTT client is not using the socket shim")
    for name in SHADOWED:
        found = Path(importlib.import_module(name).__file__).resolve().parent
        if found != SHIMS:
            raise RuntimeError("{} was loaded from {}".format(name, found))


def watch_outputs():
    """Collect what the firmware drives. Returns the outputs and their changes.

    Call after prepare() and before app.main(), so nothing is missed.
    """
    import config
    import machine
    import neopixel
    import pins
    import sim_uart
    from virtualroom.launcher.outputs import BoardOutputs

    changes = queue.SimpleQueue()  # never makes the firmware wait
    outputs = BoardOutputs(config, pins, changes.put)
    machine.sim_watch_pins(outputs.pin_written)
    neopixel.sim_watch_pixels(outputs.pixels_written)
    sim_uart.sim_watch_audio(outputs.audio_sent)
    return outputs, changes


def listen_for_commands(inputs, read_fd, write_fd, watched):
    """Apply sim commands and report outputs while the firmware runs."""
    pipes = os.fdopen(read_fd, "r"), os.fdopen(write_fd, "w")
    arguments = (inputs, *pipes, watched)
    threading.Thread(target=serve, args=arguments, daemon=True).start()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run one virtual board.")
    parser.add_argument("board")
    parser.add_argument("--firmware", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--sim-fds", type=int, nargs=2, metavar=("READ", "WRITE"))
    args = parser.parse_args(argv)
    # Python ignores Ctrl-C if its parent did; ask for it explicitly.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        app, inputs = prepare(args.board, args.firmware, args.port)
        if args.sim_fds:
            listen_for_commands(inputs, *args.sim_fds, watch_outputs())
        app.main()
    except KeyboardInterrupt:
        print("[launcher] {} stopped".format(args.board))


if __name__ == "__main__":
    main()
