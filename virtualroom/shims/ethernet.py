"""Stand-in for the firmware's ethernet.py (spec section 2).

The shims directory must come before the firmware directory on ``sys.path``, so
that this file is imported instead. The Mac's own networking is used, so there
is nothing to connect.
"""

# Reported in the board's status message.
FAKE_IP = "127.0.0.1"


class EthernetService:
    def update(self, now_ms):
        return True

    def is_ready(self):
        return True

    def ip_address(self):
        return FAKE_IP
