"""Commands the launcher carries out itself (spec 9.3 and 7.2).

Start, stop and restart boards, re-read the board configs, clear what a board
has saved, and the crash and power faults.
"""

import json

# Commands whose value is a board ID.
BOARD_ACTIONS = ("start", "stop", "restart", "clear_state")
# The only file the firmware saves: a doorknob combination set over MQTT.
SAVED_STATE_FILE = "doorknob_config.json"


def parse_command(text):
    """Return (action, value), or raise ValueError."""
    try:
        command = json.loads(text)
    except ValueError:
        raise ValueError("payload is not valid JSON")
    if not isinstance(command, dict) or len(command) != 1:
        raise ValueError("give exactly one command in a JSON object")
    ((action, value),) = command.items()
    if action == "reload_configs":
        if value is not True:
            raise ValueError("reload_configs needs the value true")
    elif action not in BOARD_ACTIONS:
        raise ValueError("unsupported command {!r}".format(action))
    elif not isinstance(value, str):
        raise ValueError("{!r} needs a board ID".format(action))
    return action, value


def parse_offline(text):
    """Return (mode, enabled) from a fault/offline payload."""
    try:
        command = json.loads(text)
    except ValueError:
        raise ValueError("payload is not valid JSON")
    if not isinstance(command, dict) or set(command) != {"mode", "enabled"}:
        raise ValueError('give "mode" and "enabled" in a JSON object')
    if command["mode"] not in ("crash", "power"):
        raise ValueError('mode must be "crash" or "power"')
    if type(command["enabled"]) is not bool:
        raise ValueError('"enabled" must be true or false')
    return command["mode"], command["enabled"]


class Control:
    def __init__(self, supervisor, channel, load_boards):
        """``load_boards()`` re-reads the configs, returning (specs, rooms)."""
        self.supervisor = supervisor
        self.channel = channel
        self.load_boards = load_boards

    def handle(self, site, room, topic, text):
        """Called by the channel; the work happens on the supervisor's thread."""
        self.supervisor.submit(lambda: self.run(site, room, topic, text))

    def run(self, site, room, topic, text):
        try:
            action, value = parse_command(text)
            if action == "reload_configs":
                self._reload(site, room)
                return
            self._check_board(value, site, room)
            if action == "clear_state":
                self._clear_state(value)
            else:
                getattr(self.supervisor, action)(value)
        except (ValueError, OSError) as exc:
            self.channel.reject(site, room, topic, str(exc))

    def handle_offline(self, site, room, topic, board, text):
        """A fault/offline command, also carried out on the supervisor's thread."""
        self.supervisor.submit(
            lambda: self.run_offline(site, room, topic, board, text)
        )

    def run_offline(self, site, room, topic, board, text):
        try:
            mode, enabled = parse_offline(text)
            self._check_board(board, site, room)
            self.supervisor.set_fault(board, mode, enabled)
        except (ValueError, OSError) as exc:
            self.channel.reject(site, room, topic, str(exc))

    def _reload(self, site, room):
        # Raises, leaving the old list in place, if any config is unusable.
        specs, rooms = self.load_boards()
        # Running boards carry on; they read their new config when restarted.
        self.channel.set_boards(rooms)
        self.supervisor.set_specs(specs)
        self.channel.announce(site, room, "reloaded {} board configs".format(len(specs)))

    def _clear_state(self, board):
        """Delete a board's saved settings. Takes effect at its next start."""
        if board not in self.supervisor.specs:
            raise ValueError("no config for {} any more".format(board))
        _command, work_dir = self.supervisor.specs[board]
        saved = work_dir / SAVED_STATE_FILE
        existed = saved.exists()
        saved.unlink(missing_ok=True)
        message = "cleared saved state" if existed else "no saved state to clear"
        self.channel.log(board, "{}: {}".format(board, message))

    def _check_board(self, board, site, room):
        if self.channel.boards.get(board) != (site, room):
            raise ValueError("no board {} here".format(board))
