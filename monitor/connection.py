"""The monitor's connection to a broker (spec 9.4).

This only listens. Commands are sent by commands.py and nowhere else, and the
monitor sets no Last Will. Tests check that this stays true.
"""

import paho.mqtt.client as mqtt

# Never a board ID: a second client with the same ID disconnects the first.
CLIENT_ID = "room-monitor"


class Connection:
    def __init__(self, model, hosts, port, site, room, name=None,
                 login=(None, None), client=None):
        self.model = model
        self.hosts, self.port = list(hosts), port
        self.host = self.hosts[0]
        self.error = None
        self.on_lost = lambda: None  # called when the connection drops
        base = "morseflow/{}/{}/+".format(site, room)
        self.topics = [
            base + suffix for suffix in ("/status", "/state", "/event", "/cmd/#")
        ]
        client_id = "{}-{}".format(CLIENT_ID, name) if name else CLIENT_ID
        self.client = client or mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id=client_id
        )
        if login[0] is not None:
            self.client.username_pw_set(*login)

    def start(self):
        self.client.on_connect = self._on_connect
        self.client.on_connect_fail = self._on_connect_fail
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = lambda client, data, message: self.model.on_message(
            message.topic, message.payload, message.retain
        )
        self.client.connect_async(self.host, self.port)
        self.client.loop_start()

    def stop(self):
        self.client.disconnect()
        self.client.loop_stop()

    def _on_connect(self, client, data, flags, reason_code, properties):
        if reason_code != 0:  # for example, a wrong password
            self.error = "{} refused the connection: {}".format(self.host, reason_code)
            return
        self.error = None
        self.model.set_connected(True)
        client.subscribe([(topic, 0) for topic in self.topics])

    def _on_connect_fail(self, client, data):
        """Nothing answered, so try the profile's next address."""
        self.error = "cannot reach {}".format(self.host)
        position = self.hosts.index(self.host)
        self.host = self.hosts[(position + 1) % len(self.hosts)]
        client.connect_async(self.host, self.port)

    def _on_disconnect(self, client, data, flags, reason_code, properties):
        self.model.set_connected(False)
        self.on_lost()
