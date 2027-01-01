"""Base of the entities."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SnmpCoordinator
from .device import Interface

# Between the parts of a unique ID: never in an entry ID, and an interface's name is always the middle part.
SEPARATOR = "|"


def unique_id(entry_id: str, key: str, interface: str = "") -> str:
    """Unique ID of an entity of the device, or of one of its interfaces."""
    return SEPARATOR.join((entry_id, interface, key))


def interface_of(value: str) -> tuple[str, str]:
    """Interface (empty for the device) and key of a unique ID."""
    _, _, rest = value.partition(SEPARATOR)
    interface, _, key = rest.rpartition(SEPARATOR)
    return interface, key


class SnmpEntity(CoordinatorEntity[SnmpCoordinator]):
    """An entity of the device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: SnmpCoordinator, key: str) -> None:
        """Initialize."""
        super().__init__(coordinator)
        entry, identity, profile = coordinator.config_entry, coordinator.identity, coordinator.profile
        self._attr_unique_id = unique_id(entry.entry_id, key)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            connections={(CONNECTION_NETWORK_MAC, identity.mac)} if identity.mac else set(),
            name=entry.title,
            manufacturer=profile.manufacturer or identity.manufacturer,
            model=profile.model or identity.model or identity.description or None,
            sw_version=identity.firmware,
            serial_number=identity.serial,
            configuration_url=coordinator.admin_page,
        )


class SnmpInterfaceEntity(SnmpEntity):
    """An entity of one interface."""

    def __init__(self, coordinator: SnmpCoordinator, key: str, interface: str) -> None:
        """Initialize."""
        super().__init__(coordinator, key)
        self._key = interface
        self._attr_unique_id = unique_id(coordinator.config_entry.entry_id, key, interface)
        known = coordinator.data.interfaces.get(interface)
        self._attr_translation_placeholders = {"port": known.label if known else interface}

    @property
    def interface(self) -> Interface | None:
        """The interface at the last poll, None when the device no longer lists it."""
        return self.coordinator.data.interfaces.get(self._key)

    @property
    def available(self) -> bool:
        """An interface can disappear: module taken out, name changed."""
        return super().available and self.interface is not None
