"""Constants for the Feit Electric integration."""

from __future__ import annotations

import logging

DOMAIN = "feit_electric"
LOGGER = logging.getLogger(__package__)

PLATFORMS = ["binary_sensor", "fan", "light", "number", "select", "sensor", "switch"]

# Config entry data
CONF_ACCOUNT = "account"
CONF_DEVICES = "devices"
CONF_USER_CODE = "user_code"
CONF_TOKEN_INFO = "token_info"
CONF_TERMINAL_ID = "terminal_id"
CONF_ENDPOINT = "endpoint"

# Config entry options
CONF_MODE = "mode"
CONF_CLOUD_DEVICES = "cloud_devices"
CONF_POLL_INTERVAL = "poll_interval"

# Services
SERVICE_COLOR_CYCLE = "color_cycle"
SERVICE_STOP_COLOR_CYCLE = "stop_color_cycle"
ATTR_SECONDS = "seconds"

MODE_LOCAL = "local"
MODE_CLOUD = "cloud"
MODE_AUTO = "auto"
MODES = [MODE_LOCAL, MODE_AUTO, MODE_CLOUD]

DEFAULT_POLL_INTERVAL = 30
CLOUD_POLL_SECONDS = 300

VERSIONS = ["3.1", "3.2", "3.3", "3.4", "3.5"]
VERSION_AUTO = "auto"

# The app registration Home Assistant uses for the Tuya QR-code login. The
# Tuya device sharing SDK only works with it, and it is not a secret.
TUYA_CLIENT_ID = "HA_3y9q4ak7g4ephrvke"
TUYA_SCHEMA = "haauthorize"
