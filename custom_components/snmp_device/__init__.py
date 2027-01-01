"""SNMP Device: switches and other SNMP equipment as devices, set up from the UI."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .client import SnmpClient, SnmpError
from .const import CONF_PERIODS, DOMAIN, ISSUE_YAML
from .coordinator import SnmpConfigEntry, SnmpCoordinator, store_for
from .entity import interface_of, unique_id
from .sensor import PERIOD_KEYS
from .web import async_admin_page
from .yaml_sensors import async_yaml_sensors

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]


def _issue_id(entry: SnmpConfigEntry) -> str:
    return f"{ISSUE_YAML}_{entry.entry_id}"


async def async_setup_entry(hass: HomeAssistant, entry: SnmpConfigEntry) -> bool:
    """Set up a device."""
    try:
        client = await SnmpClient.async_create(hass, entry.data)
    except SnmpError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="no_answer", translation_placeholders={"error": str(err)}
        ) from err
    entry.async_on_unload(client.close)
    coordinator = SnmpCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    coordinator.admin_page = await async_admin_page(hass, entry.entry_id, entry.data[CONF_HOST])
    entry.runtime_data = coordinator
    _remove_unchosen(hass, entry)
    if coordinator.takeover:
        await _async_take_over(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: SnmpConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SnmpConfigEntry) -> bool:
    """Unload a device."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_save()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: SnmpConfigEntry) -> None:
    """Delete the saved totals of a removed device."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))
    await store_for(hass, entry.entry_id).async_remove()


@callback
def _remove_unchosen(hass: HomeAssistant, entry: SnmpConfigEntry) -> None:
    """Delete the entities of the interfaces, and of the periods, that are no longer chosen."""
    registry = er.async_get(hass)
    chosen = set(entry.runtime_data.interfaces)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        interface, key = interface_of(entity.unique_id)
        if (interface and interface not in chosen) or (key in PERIOD_KEYS and not entry.options.get(CONF_PERIODS)):
            registry.async_remove(entity.entity_id)


async def _async_take_over(hass: HomeAssistant, entry: SnmpConfigEntry) -> None:
    """Give the totals the entity IDs of the YAML sensors, hence their history, once these are gone."""
    coordinator = entry.runtime_data
    registry = er.async_get(hass)
    wanted = {
        unique_id(entry.entry_id, direction, key): entity_id
        for key, directions in coordinator.takeover.items()
        if key in coordinator.interfaces
        for direction, entity_id in directions.items()
    }
    current = {uid: registry.async_get_entity_id("sensor", DOMAIN, uid) for uid in wanted}
    in_yaml = await async_yaml_sensors(hass)
    waiting = [
        entity_id
        for uid, entity_id in wanted.items()
        if in_yaml is None
        or entity_id in in_yaml
        or current[uid] is None
        or (hass.states.get(entity_id) is not None and current[uid] != entity_id)
        or (registry.async_get(entity_id) is not None and current[uid] != entity_id)
    ]
    if waiting:
        ir.async_create_issue(
            hass,
            DOMAIN,
            _issue_id(entry),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_YAML,
            translation_placeholders={
                "name": entry.title,
                "host": entry.data[CONF_HOST],
                "count": str(len(waiting)),
                "entities": "\n".join(f"- `{entity_id}`" for entity_id in sorted(waiting)),
            },
        )
        return
    for uid, entity_id in wanted.items():
        if (own := current[uid]) and own != entity_id:
            registry.async_update_entity(own, new_entity_id=entity_id)
            # Before Home Assistant 2026, the state written at startup for the old ID stays.
            hass.states.async_remove(own)
    coordinator.async_taken_over()
    await coordinator.async_save()
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))
