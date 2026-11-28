"""The _launcher commands (spec 9.3 and 7.2).

Start, stop and restart boards, re-read the board configs, and clear what a
board has saved.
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
