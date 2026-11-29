"""The panel's MQTT connection to the sim control channel (spec 9.3).

Keeps the latest of everything the launcher publishes, and passes each change to
any browser that is listening.
"""

import json
import os
import queue
import threading
from collections import deque

import paho.mqtt.client as mqtt

from panel.firing_log import FiringLog
from virtualroom.launcher.guard import check_broker

SIM_ROOT = "morseflow-sim"
# A literal address, not a name, so no lookup can send this anywhere else.
LOOPBACK = "127.0.0.1"
LOG_LENGTH = 100


class Bridge:
    def __init__(self, port, client=None):
        self.port = port
        self.client = client or mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id="virtualroom-panel-{}".format(os.getpid()),
        )
        self.connected = False
        self._views = {}  # board ID: its view/inputs
        self._status = {}  # (site, room): the boards in its _launcher/status
        self._outputs = {}  # board ID: its view/outputs
        # board ID: {output: its latest change}, so the page can show that it
        # fired even when it is already off again.
        self._changes = {}
        self._change_count = 0
        # Kept when boards stop or the broker is lost: it is history.
        self._firings = FiringLog()
        self._log = deque(maxlen=LOG_LENGTH)
        self._listeners = set()
        self._lock = threading.RLock()

    def start(self):
        check_broker(LOOPBACK, self.port)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = lambda client, data, message: self.handle(
            message.topic, message.payload
        )
        self.client.connect_async(LOOPBACK, self.port)
        self.client.loop_start()

    def stop(self):
        self.client.disconnect()
        self.client.loop_stop()

    def publish(self, topic, payload):
        """Send a command, never retained. False if the broker is not connected."""
        if not self.connected:
            return False
        self.client.publish(topic, payload, qos=1, retain=False)
        return True

    def handle(self, topic, payload):
        parts = topic.split("/")
        if len(parts) < 5 or parts[0] != SIM_ROOT:
            return
        site, room, name = parts[1:4]
        try:
            data = json.loads(payload) if payload else None
        except ValueError:
            return
        with self._lock:
            if name == "_launcher" and parts[4:] == ["status"]:
                _put(self._status, (site, room), data and data.get("boards"))
            elif name == "_launcher" and parts[4:] == ["log"] and data:
                self._log.append(data)
            elif parts[4:] == ["view", "inputs"]:
                _put(self._views, name, data)
            elif parts[4:] == ["view", "outputs"]:
                _put(self._outputs, name, data)
                if data is None:  # the board has stopped
                    self._changes.pop(name, None)
            elif parts[4:] == ["view", "fired"] and data:
                self._fired(name, data)
            else:
                return  # commands, including our own, are not state
            self._tell_listeners()

    def snapshot(self):
        with self._lock:
            boards = {}
            for room in self._status.values():
                boards.update(room)
            return {
                "connected": self.connected,
                "boards": boards,  # empty when no launcher is running
                "views": dict(self._views),
                "outputs": dict(self._outputs),
                "changes": {b: dict(c) for b, c in self._changes.items()},
                "log": list(self._log),
                "firings": list(self._firings.entries),
                "firings_version": self._firings.version,
            }

    def listen(self):
        """A queue that receives the current snapshot, then each new one."""
        updates = queue.Queue(maxsize=20)
        with self._lock:
            updates.put(self.snapshot())
            self._listeners.add(updates)
        return updates

    def stop_listening(self, updates):
        with self._lock:
            self._listeners.discard(updates)

    def clear_firings(self):
        with self._lock:
            self._firings.clear()
            self._tell_listeners()

    def _fired(self, board, change):
        self._firings.add(board, change)
        self._change_count += 1
        latest = {"n": self._change_count}  # a new number each time
        if "ms" in change:
            latest["ms"] = change["ms"]
        self._changes.setdefault(board, {})[change.get("key")] = latest

    def _tell_listeners(self):
        snapshot = self.snapshot()
        for updates in self._listeners:
            if updates.full():  # a slow browser only needs the newest
                updates.get_nowait()
            updates.put_nowait(snapshot)

    def _on_connect(self, client, data, flags, reason_code, properties):
        client.subscribe("{}/+/+/#".format(SIM_ROOT), qos=1)
        with self._lock:
            self.connected = True
            self._tell_listeners()

    def _on_disconnect(self, client, data, flags, reason_code, properties):
        with self._lock:
            self.connected = False
            # May be out of date; retained messages arrive again on reconnect.
            self._views.clear()
            self._status.clear()
            self._outputs.clear()
            self._changes.clear()
            self._tell_listeners()


def _put(store, key, value):
    """Store a value; None (an empty retained message) removes it."""
    if value is None:
        store.pop(key, None)
    else:
        store[key] = value
