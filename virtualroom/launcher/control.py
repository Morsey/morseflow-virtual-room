"""The _launcher commands: start, stop and restart boards (spec 9.3)."""

import json

ACTIONS = ("start", "stop", "restart")


def parse_command(text):
    """Return (action, board ID), or raise ValueError."""
    try:
        command = json.loads(text)
    except ValueError:
        raise ValueError("payload is not valid JSON")
    if not isinstance(command, dict) or len(command) != 1:
        raise ValueError("give exactly one command in a JSON object")
    ((action, value),) = command.items()
    if action not in ACTIONS:
        raise ValueError("unsupported command {!r}".format(action))
    if not isinstance(value, str):
        raise ValueError("{!r} needs a board ID".format(action))
    return action, value


class Control:
    def __init__(self, supervisor, channel):
        self.supervisor = supervisor
        self.channel = channel

    def handle(self, site, room, topic, text):
        """Called by the channel; the work happens on the supervisor's thread."""
        self.supervisor.submit(lambda: self.run(site, room, topic, text))

    def run(self, site, room, topic, text):
        try:
            action, board = parse_command(text)
            self._check_board(board, site, room)
            getattr(self.supervisor, action)(board)
        except ValueError as exc:
            self.channel.reject(site, room, topic, str(exc))

    def _check_board(self, board, site, room):
        if self.channel.boards.get(board) != (site, room):
            raise ValueError("no board {} here".format(board))
