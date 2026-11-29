"""The launcher's side of the sim control channel (spec 9.3).

Listens on morseflow-sim/..., passes each input command to its board, and
publishes the boards' inputs and outputs, the launcher's status and any
rejections.
"""

import json
import os
import threading

import paho.mqtt.client as mqtt

from virtualroom.launcher.board_link import BoardLink
from virtualroom.launcher.guard import check_broker
from virtualroom.launcher.sim_commands import NO_TARGET
from virtualroom.launcher.supervisor import say

SIM_ROOT = "morseflow-sim"
# A literal address, not a name, so no lookup can send this anywhere else.
LOOPBACK = "127.0.0.1"


class SimChannel:
    def __init__(self, boards, port, client=None):
        """``boards`` maps each board ID that exists to its (site, room)."""
        self.boards = dict(boards)
        self._latest = dict(boards)  # as last read from the configs
        self.port = port
        self.client = client or mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id="virtualroom-launcher-{}".format(os.getpid()),
        )
        # Called with (site, room, topic, payload) for each _launcher command.
        self.on_command = lambda *command: None
        # Called with (site, room, topic, board, payload) for fault/offline.
        self.on_offline = lambda *command: None
        self.links = {}  # one per running board
        self._views = {}
        self._outputs = {}
        self._status = {}
        self._stopping = False
        self._lock = threading.RLock()  # several threads reply and publish

    def start(self):
        check_broker(LOOPBACK, self.port)
        self.client.on_connect = self._on_connect
        self.client.on_message = lambda client, data, message: self.handle(
            message.topic, message.payload, message.retain
        )
        # If the launcher is killed, the broker clears the status for it. MQTT
        # allows only one such message, and all boards normally share a room.
        for site, room in self._rooms()[:1]:
            self.client.will_set(
                self._launcher_topic(site, room, "status"), b"", qos=1, retain=True
            )
        # Keeps trying if the broker is not running yet, or restarts.
        self.client.connect_async(LOOPBACK, self.port)
        self.client.loop_start()

    def stop(self):
        with self._lock:
            self._stopping = True
            # Nothing will be running, so remove everything retained.
            if self.client.is_connected():
                topics = [self._topic(board, "view/inputs") for board in self._views]
                topics += [self._topic(b, "view/outputs") for b in self._outputs]
                topics += [self._launcher_topic(s, r, "status") for s, r in self._rooms()]
                for topic in topics:
                    cleared = self.client.publish(topic, b"", qos=1, retain=True)
                    cleared.wait_for_publish(timeout=1)
        self.client.disconnect()
        self.client.loop_stop()
        for link in list(self.links.values()):
            link.close()

    # ---- told to us by the supervisor

    def new_link(self, board):
        """The pipes for a board process that is about to start."""
        link = BoardLink(lambda reply: self.on_reply(board, link, reply))
        with self._lock:
            # A (re)started board uses its latest config, including its room.
            if board in self._latest:
                self.boards[board] = self._latest[board]
            self.links[board] = link
        return link

    def board_stopped(self, board):
        with self._lock:
            link = self.links.pop(board, None)
            if link:
                link.close()
            # Its simulated inputs and its outputs have gone with it.
            for views, name in ((self._views, "inputs"), (self._outputs, "outputs")):
                if views.pop(board, None) is not None:
                    topic = self._topic(board, "view/" + name)
                    self.client.publish(topic, b"", qos=1, retain=True)

    def status_changed(self, status):
        with self._lock:
            self._status = status
            self._publish_status()

    def set_boards(self, rooms):
        """The configs have been re-read."""
        with self._lock:
            self._latest = dict(rooms)
            # Running boards keep their topics until they are restarted.
            running = {b: self.boards[b] for b in self.links}
            self.boards = {**rooms, **running}
            if self.client.is_connected():
                self._subscribe()

    def announce(self, site, room, message):
        say("launcher", message)
        self._publish_log(site, room, {"message": message})

    def log(self, board, message):
        """A message about one board, for _launcher/log."""
        if board in self.boards:
            self._publish_log(*self.boards[board], {"message": message})

    # ---- messages

    def handle(self, topic, payload, retained):
        """One message from the broker."""
        parts = topic.split("/")
        if len(parts) < 5 or parts[0] != SIM_ROOT:
            return
        site, room = parts[1:3]
        # Bytes that are not text become invalid JSON, which is then rejected.
        text = payload.decode("utf-8", errors="replace")
        if parts[3:] == ["_launcher", "cmd"]:
            if retained:
                self.reject(site, room, topic, "retained commands are not accepted")
            else:
                self.on_command(site, room, topic, text)
        elif parts[4:] == ["fault", "offline"]:
            # Acts on the whole process, so the board cannot do it itself.
            if retained:
                self.reject(site, room, topic, "retained commands are not accepted")
            else:
                self.on_offline(site, room, topic, parts[3], text)
        elif len(parts) >= 6 and parts[4] in ("in", "fault"):
            reason = self._forward(parts, topic, text, retained)
            if reason:
                self.reject(site, room, topic, reason)

    def _forward(self, parts, topic, text, retained):
        """Pass an input or fault command to its board, or return why not."""
        site, room, board = parts[1:4]
        if retained:
            return "retained commands are not accepted"
        if self.boards.get(board) != (site, room):
            return "no board {} here".format(board)
        kind = parts[5] if parts[4] == "in" else "fault/" + parts[5]
        if len(parts) != (6 if kind in NO_TARGET else 7):
            return "unsupported topic"
        if self._status.get(board, {}).get("fault") == "power":
            return "board {} is powered off".format(board)
        command = {
            "kind": kind,
            "target": "".join(parts[6:]),  # some topics have none
            "payload": text,
            "topic": topic,
        }
        link = self.links.get(board)
        if link is None or not link.send(command):
            return "board {} is not running".format(board)
        return None

    def on_reply(self, board, link, reply):
        """From a board: its inputs, its outputs, or why it rejected a command."""
        with self._lock:
            # Ignore anything left over from a process that has been replaced.
            if self._stopping or self.links.get(board) is not link:
                return
            if "outputs" in reply:
                self._on_outputs(board, reply["outputs"], reply["fired"])
                return
            if "view" not in reply:
                self.reject(*self.boards[board], reply["topic"], reply["error"])
                return
            self._views[board] = reply["view"]
            self._publish_view(self._views, board, "inputs")

    def _on_outputs(self, board, outputs, fired):
        # Changes are news, not state: any made while the broker is away are
        # dropped rather than delivered late.
        if self.client.is_connected():
            for change in fired:
                topic = self._topic(board, "view/fired")
                self.client.publish(topic, json.dumps(change), qos=1)
        self._outputs[board] = outputs
        self._publish_view(self._outputs, board, "outputs")

    def reject(self, site, room, topic, reason):
        say("launcher", "rejected {}: {}".format(topic, reason))
        self._publish_log(site, room, {"rejected": topic, "reason": reason})

    # ---- publishing

    def _subscribe(self):
        for site, room in self._rooms():
            for group in ("in", "fault"):
                topic = "{}/{}/{}/+/{}/#".format(SIM_ROOT, site, room, group)
                self.client.subscribe(topic, qos=1)
            self.client.subscribe(self._launcher_topic(site, room, "cmd"), qos=1)

    def _on_connect(self, client, data, flags, reason_code, properties):
        self._subscribe()
        # The broker may have restarted and forgotten the retained messages.
        with self._lock:
            for board in self._views:
                self._publish_view(self._views, board, "inputs")
            for board in self._outputs:
                self._publish_view(self._outputs, board, "outputs")
            self._publish_status()

    def _publish_view(self, views, board, name):
        self.client.publish(
            self._topic(board, "view/" + name),
            json.dumps(views[board]), qos=1, retain=True,
        )

    def _publish_status(self):
        if self._stopping or not self._status:
            return
        for site, room in self._rooms():
            boards = {
                board: state for board, state in self._status.items()
                if self.boards.get(board) == (site, room)
            }
            self.client.publish(
                self._launcher_topic(site, room, "status"),
                json.dumps({"boards": boards}), qos=1, retain=True,
            )

    def _publish_log(self, site, room, entry):
        self.client.publish(
            self._launcher_topic(site, room, "log"), json.dumps(entry), qos=1
        )

    def _rooms(self):
        return sorted(set(self.boards.values()))

    def _launcher_topic(self, site, room, suffix):
        return "{}/{}/{}/_launcher/{}".format(SIM_ROOT, site, room, suffix)

    def _topic(self, board, suffix):
        site, room = self.boards[board]
        return "{}/{}/{}/{}/{}".format(SIM_ROOT, site, room, board, suffix)
