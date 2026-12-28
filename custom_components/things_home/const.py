"""Constants for the unofficial Things integration."""

from datetime import timedelta

DOMAIN = "things_home"
CONF_TAG = "tag"
CONF_ALLOW_WRITES = "allow_writes"
CONF_LIST_ALL = "list_all"
DEFAULT_TAG = "Home"
SCAN_INTERVAL = timedelta(seconds=60)
STORAGE_VERSION = 1
