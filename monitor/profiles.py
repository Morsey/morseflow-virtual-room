"""Which broker to watch (spec 9.4). The broker is the only difference."""

import os

PROFILES = {
    # The virtual room's broker, on this Mac.
    "virtual": ("localhost",),
    # The room itself: by name on its network, otherwise over Tailscale.
    "real": ("cmcm.local", "cmcm"),
}


def credentials(environment=os.environ):
    """(username, password) from the environment, or (None, None).

    Never kept in a file or given on the command line.
    """
    return (
        environment.get("MONITOR_MQTT_USERNAME") or None,
        environment.get("MONITOR_MQTT_PASSWORD") or None,
    )
