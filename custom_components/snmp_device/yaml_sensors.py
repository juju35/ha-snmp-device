"""The traffic sensors of the core SNMP integration, written in YAML, that an interface can take over."""

from __future__ import annotations

import logging

from homeassistant.config import async_hass_config_yaml, config_per_platform
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_UNIQUE_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

from .device import IF_HC_IN_OCTETS, IF_HC_OUT_OCTETS, IF_IN_OCTETS, IF_OUT_OCTETS, Interface

_LOGGER = logging.getLogger(__name__)

CORE_DOMAIN = "snmp"
COLUMNS = {
    IF_IN_OCTETS: "received",
    IF_HC_IN_OCTETS: "received",
    IF_OUT_OCTETS: "sent",
    IF_HC_OUT_OCTETS: "sent",
}


async def async_yaml_sensors(hass: HomeAssistant, host: str | None = None) -> dict[str, str] | None:
    """OID by entity ID of the SNMP sensors in the YAML files now, None when these cannot be read."""
    try:
        config = await async_hass_config_yaml(hass)
    except (HomeAssistantError, OSError) as err:
        _LOGGER.debug("YAML configuration not read: %s", err)
        return None
    registry = er.async_get(hass)
    sensors: dict[str, str] = {}
    for platform, settings in config_per_platform(config, "sensor"):
        if platform != CORE_DOMAIN or (host is not None and settings.get(CONF_HOST) != host):
            continue
        entity_id = None
        if unique_id := settings.get(CONF_UNIQUE_ID):
            entity_id = registry.async_get_entity_id("sensor", CORE_DOMAIN, str(unique_id))
        entity_id = entity_id or f"sensor.{slugify(str(settings.get(CONF_NAME, 'SNMP')))}"
        sensors[entity_id] = str(settings.get("baseoid", "")).lstrip(".")
    return sensors


def match_interfaces(sensors: dict[str, str], interfaces: dict[str, Interface]) -> dict[str, dict[str, str]]:
    """Interface → {"received": entity ID, "sent": entity ID} of the sensors that count its traffic."""
    by_index = {interface.index: key for key, interface in interfaces.items()}
    matches: dict[str, dict[str, str]] = {}
    for entity_id, oid in sensors.items():
        column, _, index = oid.rpartition(".")
        if (direction := COLUMNS.get(column)) and (key := by_index.get(index)):
            matches.setdefault(key, {}).setdefault(direction, entity_id)
    return matches
