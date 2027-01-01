"""Diagnostics, without what identifies the network."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .const import CONF_AUTH_KEY, CONF_COMMUNITY, CONF_PRIV_KEY, CONF_TAKEOVER
from .coordinator import SnmpConfigEntry
from .device import text

TO_REDACT = {CONF_HOST, CONF_USERNAME, CONF_COMMUNITY, CONF_AUTH_KEY, CONF_PRIV_KEY, CONF_TAKEOVER}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: SnmpConfigEntry) -> dict[str, Any]:
    """What helps to understand a problem: the tables as read."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "data": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
        "last_update_success": coordinator.last_update_success,
        "identity": async_redact_data(asdict(coordinator.identity), {"name", "mac", "serial"}),
        "profile_sensors": {key: sensor["oid"] for key, sensor in coordinator.profile_sensors.items()},
        "uptime": data.uptime,
        "cpu": data.cpu,
        "memory": data.memory,
        "extra": {key: text(value) for key, value in data.extra.items()},
        # The aliases are written by the user: rooms, people.
        "interfaces": [async_redact_data(asdict(interface), {"alias"}) for interface in data.interfaces.values()],
        "traffic": {
            key: {direction: traffic.as_dict() for direction, traffic in directions.items()}
            for key, directions in coordinator.traffic.items()
        },
        "takeover_pending": len(coordinator.takeover),
    }
