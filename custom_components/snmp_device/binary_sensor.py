"""Link of each interface, and whether the device answers."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SnmpConfigEntry, SnmpCoordinator
from .entity import SnmpEntity, SnmpInterfaceEntity

PARALLEL_UPDATES = 0

ONLINE = BinarySensorEntityDescription(
    key="online",
    translation_key="online",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
    entity_category=EntityCategory.DIAGNOSTIC,
)
LINK = BinarySensorEntityDescription(
    key="link", translation_key="link", device_class=BinarySensorDeviceClass.CONNECTIVITY
)


async def async_setup_entry(
    hass: HomeAssistant, entry: SnmpConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Create the entities."""
    coordinator = entry.runtime_data
    async_add_entities([OnlineSensor(coordinator), *(LinkSensor(coordinator, key) for key in coordinator.interfaces)])


class OnlineSensor(SnmpEntity, BinarySensorEntity):
    """Whether the device answered the last poll."""

    entity_description = ONLINE

    def __init__(self, coordinator: SnmpCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator, ONLINE.key)

    @property
    def available(self) -> bool:
        """Always: a silent device is the information."""
        return True

    @property
    def is_on(self) -> bool:
        """On when it answers."""
        return self.coordinator.last_update_success


class LinkSensor(SnmpInterfaceEntity, BinarySensorEntity):
    """Whether something is connected to the interface."""

    entity_description = LINK

    def __init__(self, coordinator: SnmpCoordinator, interface: str) -> None:
        """Initialize."""
        super().__init__(coordinator, LINK.key, interface)

    @property
    def is_on(self) -> bool | None:
        """On when the link is up."""
        return self.interface.up if self.interface else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Names and speed of the interface."""
        if (interface := self.interface) is None:
            return {}
        return {
            "interface": interface.key,
            "alias": interface.alias or None,
            "enabled": interface.enabled,
            "speed_mbps": interface.speed if interface.up else None,
        }
