"""Constants of the SNMP Device integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "snmp_device"
VERSION: Final = "1.1.0"

CONF_VERSION: Final = "version"
CONF_COMMUNITY: Final = "community"
CONF_AUTH_KEY: Final = "auth_key"
CONF_AUTH_PROTOCOL: Final = "auth_protocol"
CONF_PRIV_KEY: Final = "priv_key"
CONF_PRIV_PROTOCOL: Final = "priv_protocol"
CONF_INTERFACES: Final = "interfaces"
CONF_PERIODS: Final = "periods"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_TAKEOVER: Final = "takeover"

DEFAULT_PORT: Final = 161
DEFAULT_COMMUNITY: Final = "public"
VERSION_1: Final = "1"
VERSION_2C: Final = "2c"
VERSION_3: Final = "3"
VERSIONS: Final = [VERSION_2C, VERSION_1, VERSION_3]
PROTOCOL_NONE: Final = "none"
AUTH_PROTOCOLS: Final = [PROTOCOL_NONE, "md5", "sha", "sha224", "sha256", "sha384", "sha512"]
PRIV_PROTOCOLS: Final = [PROTOCOL_NONE, "des", "aes128", "aes192", "aes256"]

# 32-bit counters wrap in 34 s on a saturated gigabit link: 30 s still sees every wrap.
DEFAULT_SCAN_INTERVAL: Final = 30
MIN_SCAN_INTERVAL: Final = 10
MAX_SCAN_INTERVAL: Final = 600

REQUEST_TIMEOUT: Final = 3
REQUEST_RETRIES: Final = 2
# How long the admin page has to answer, when the device is set up.
WEB_TIMEOUT: Final = 2
# Objects asked in one GET, and columns read side by side in one table request.
MAX_OBJECTS: Final = 20
MAX_COLUMNS: Final = 10
# Values asked in one table request: what fits in one Ethernet packet.
BULK_VALUES: Final = 40
# A table longer than this is cut: an agent whose OIDs never end must not hold Home Assistant.
MAX_ROWS: Final = 2000
# Longest text kept from the device (names, descriptions).
MAX_TEXT: Final = 255

# What hardly changes (name, firmware, aliases) is read again this often, and after a restart of the device.
IDENTITY_INTERVAL: Final = timedelta(hours=1)
STORAGE_VERSION: Final = 1
SAVE_DELAY: Final = 300

PROFILE_FOLDER: Final = "snmp_device"
MAX_PROFILE_SIZE: Final = 64 * 1024
ISSUE_YAML: Final = "remove_yaml"
