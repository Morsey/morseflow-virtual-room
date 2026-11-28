"""The launcher's side of the sim control channel (spec 9.3): inputs only.

Listens on morseflow-sim/..., passes each command to its board, and publishes
the board's current inputs, or why a command was rejected.
"""

import json
import os
import threading

import paho.mqtt.client as mqtt

from virtualroom.launcher.board_link import BoardLink
from virtualroom.launcher.guard import check_broker
from virtualroom.launcher.supervisor import say

SIM_ROOT = "morseflow-sim"
# A literal address, not a name, so no lookup can send this anywhere else.
LOOPBACK = "127.0.0.1"


class SimChannel:
    def __init__(self, boards, port, client=None):
        """``boards`` maps each board ID to its (site, room)."""
        self.boards = boards
        self.port = port
        self.client = client or mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id="virtualroom-launcher-{}".format(os.getpid()),
        )
        self.links = {
            board: BoardLink(lambda reply, board=board: self.on_reply(board, reply))
            for board in boards
        }
        self._views = {}
        self._stopping = False
        self._lock = threading.Lock()  # replies arrive on several threads

    def start(self):
        check_broker(LOOPBACK, self.port)
        self.client.on_connect = self._on_connect
        self.client.on_message = lambda client, data, message: self.handle(
            message.topic, message.payload, message.retain
        )
        # Keeps trying if the broker is not running yet, or restarts.
        self.client.connect_async(LOOPBACK, self.port)
        self.client.loop_start()

    def stop(self):
        with self._lock:
            self._stopping = True
            # The inputs no longer exist, so remove the retained views.
            if self.client.is_connected():
                for board in self._views:
                    cleared = self.client.publish(
                        self._topic(board, "view/inputs"), b"", qos=1, retain=True
                    )
                    cleared.wait_for_publish(timeout=1)
        self.client.disconnect()
        self.client.loop_stop()
        for link in self.links.values():
            link.close()

    def handle(self, topic, payload, retained):
        """One message from morseflow-sim/<site>/<room>/<board>/in/..."""
        parts = topic.split("/")
        if len(parts) < 6 or parts[0] != SIM_ROOT or parts[4] != "in":
            return
        site, room, board = parts[1:4]
        reason = None
        if retained:
            reason = "retained commands are not accepted"
        elif self.boards.get(board) != (site, room):
            reason = "no board {} is running here".format(board)
        elif len(parts) != (6 if parts[5] == "dial" else 7):
            reason = "unsupported input topic"
        else:
            command = {
                "kind": parts[5],
                "target": "".join(parts[6:]),  # the dial topic has none
                # Bytes that are not text become invalid JSON, rejected by the board.
                "payload": payload.decode("utf-8", errors="replace"),
                "topic": topic,
            }
            if not self.links[board].send(command):
                reason = "board {} has stopped".format(board)
        if reason:
            self._reject(site, room, topic, reason)

    def on_reply(self, board, reply):
        """A board's answer: its new view, or why it rejected a command."""
        if "view" not in reply:
            self._reject(*self.boards[board], reply["topic"], reply["error"])
            return
        with self._lock:
            if self._stopping:
                return
            self._views[board] = reply["view"]
            self._publish_view(board)

    def _on_connect(self, client, data, flags, reason_code, properties):
        for site, room in sorted(set(self.boards.values())):
            client.subscribe("{}/{}/{}/+/in/#".format(SIM_ROOT, site, room), qos=1)
        # The broker may have restarted and forgotten the retained views.
        with self._lock:
            for board in self._views:
                self._publish_view(board)

    def _publish_view(self, board):
        self.client.publish(
            self._topic(board, "view/inputs"),
            json.dumps(self._views[board]), qos=1, retain=True,
        )

    def _reject(self, site, room, topic, reason):
        say("launcher", "rejected {}: {}".format(topic, reason))
        self.client.publish(
            "{}/{}/{}/_launcher/log".format(SIM_ROOT, site, room),
            json.dumps({"rejected": topic, "reason": reason}), qos=1,
        )

    def _topic(self, board, suffix):
        site, room = self.boards[board]
        return "{}/{}/{}/{}/{}".format(SIM_ROOT, site, room, board, suffix)
