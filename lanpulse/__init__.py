"""LanPulse — Peer-to-peer Linux network monitor, Wake-on-LAN, and power control."""

APP_ID = "org.tekzel.lanpulse"
WIDGET_ID = "org.tekzel.lanpulse.widget"
__app_name__ = "LanPulse"
__version__ = "0.5.6"
__repo_url__ = "https://github.com/tekzel/LanPulse"
APP_NAME = __app_name__
VERSION = __version__
PROTOCOL_VERSION = 1

UDP_PORT = 47555
LOCAL_API_PORT = 47556
AGENT_TCP_PORT = 47557
WOL_PORT = 9

DEFAULT_SLEEP_DELAY_SEC = 15
MIN_SLEEP_DELAY_SEC = 0
MAX_SLEEP_DELAY_SEC = 300

DEFAULT_SECRET_FILE = "/etc/lanpulse/secret.key"
DEFAULT_POLL_INTERVAL_SEC = 15
HEARTBEAT_INTERVAL_SEC = 15
HEARTBEAT_TIMEOUT_SEC = 45
SLEEP_GRACE_SEC = 8.0
WAKING_TIMEOUT_SEC = 60.0
REBOOTING_TIMEOUT_SEC = 120.0
TIMESTAMP_SKEW_SEC = 30.0
NONCE_TTL_SEC = 60.0

STATES = (
    "awake",
    "sleeping_soon",
    "asleep",
    "hibernating",
    "waking",
    "rebooting",
    "off",
    "offline",
)

STATE_LABELS = {
    "awake": "Awake",
    "sleeping_soon": "Sleeping Soon",
    "asleep": "Asleep",
    "hibernating": "Hibernating",
    "waking": "Waking…",
    "rebooting": "Rebooting…",
    "off": "Off",
    "offline": "Offline",
}

WAKEABLE_STATES = ("asleep", "hibernating", "off", "offline")
POWER_ACTIONS = ("suspend", "reboot", "poweroff", "cancel_power", "status")
