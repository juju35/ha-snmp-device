"""Traffic, speed and errors of each interface, and the sensors of the device."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfDataRate,
    UnitOfInformation,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_PERIODS
from .coordinator import SnmpConfigEntry, SnmpCoordinator
from .device import Interface, number, text
from .entity import SnmpEntity, SnmpInterfaceEntity
from .traffic import Traffic

PARALLEL_UPDATES = 0
STANDARD = {"cpu", "memory"}
PERIOD_KEYS = {"received_today", "sent_today", "received_this_month", "sent_this_month"}


@dataclass(frozen=True, kw_only=True)
class TrafficDescription(SensorEntityDescription):
    """A value worked out from the traffic of one direction."""

    direction: str
    value: Callable[[Traffic], float | None]


@dataclass(frozen=True, kw_only=True)
class InterfaceDescription(SensorEntityDescription):
    """A value read from the interface."""

    value: Callable[[Interface], int | None]


@dataclass(frozen=True, kw_only=True)
class DeviceDescription(SensorEntityDescription):
    """A value of the device."""

    value: Callable[[SnmpCoordinator], float | datetime | None]


def _volume(direction: str, period: str, value: Callable[[Traffic], int]) -> TrafficDescription:
    key = f"{direction}_{period}" if period else direction
    return TrafficDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        # The total keeps bytes, like the YAML sensor it may replace.
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES if period else None,
        suggested_display_precision=2 if period else 0,
        direction=direction,
        value=value,
    )


def _rate(direction: str) -> TrafficDescription:
    return TrafficDescription(
        key=f"{direction}_rate",
        translation_key=f"{direction}_rate",
        device_class=SensorDeviceClass.DATA_RATE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfDataRate.BYTES_PER_SECOND,
        suggested_unit_of_measurement=UnitOfDataRate.KILOBYTES_PER_SECOND,
        suggested_display_precision=1,
        direction=direction,
        value=lambda traffic: traffic.rate,
    )


def _errors(direction: str) -> InterfaceDescription:
    return InterfaceDescription(
        key=f"{direction}_errors",
        translation_key=f"{direction}_errors",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda interface: getattr(interface, f"{direction}_errors"),
    )


TOTALS = (_volume("received", "", lambda t: t.total), _volume("sent", "", lambda t: t.total))
RATES = (_rate("received"), _rate("sent"))
PERIODS = (
    _volume("received", "today", lambda t: t.today),
    _volume("sent", "today", lambda t: t.today),
    _volume("received", "this_month", lambda t: t.this_month),
    _volume("sent", "this_month", lambda t: t.this_month),
)
INTERFACE_SENSORS = (
    InterfaceDescription(
        key="speed",
        translation_key="speed",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        suggested_display_precision=0,
        value=lambda interface: interface.speed if interface.up else None,
    ),
    _errors("receive"),
    _errors("send"),
)
DEVICE_SENSORS = (
    DeviceDescription(
        key="last_restart",
        translation_key="last_restart",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda coordinator: coordinator.started,
    ),
    # It changes at every poll: for those who need seconds.
    DeviceDescription(
        key="uptime",
        translation_key="uptime",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        suggested_display_precision=0,
        value=lambda coordinator: coordinator.data.uptime,
    ),
    DeviceDescription(
        key="cpu",
        translation_key="cpu",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda coordinator: coordinator.data.cpu,
    ),
    DeviceDescription(
        key="memory",
        translation_key="memory",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value=lambda coordinator: coordinator.data.memory,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: SnmpConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Create the entities. Those of the device appear the first time it gives their value."""
    coordinator = entry.runtime_data
    traffic = (*TOTALS, *RATES, *(PERIODS if entry.options.get(CONF_PERIODS) else ()))
    async_add_entities(
        entity
        for key in coordinator.interfaces
        for entity in (
            *(TrafficSensor(coordinator, description, key) for description in traffic),
            *(InterfaceSensor(coordinator, description, key) for description in INTERFACE_SENSORS),
        )
    )
    created: set[str] = set()

    @callback
    def _add_device_sensors() -> None:
        new: list[SensorEntity] = [
            DeviceSensor(coordinator, description)
            for description in DEVICE_SENSORS
            if description.key not in created and description.value(coordinator) is not None
        ]
        new += [
            ProfileSensor(coordinator, sensor)
            for key, sensor in coordinator.profile_sensors.items()
            if f"profile_{key}" not in created
            # The standard objects already give this one.
            and not (key in STANDARD and getattr(coordinator.data, key) is not None)
        ]
        created.update(entity.entity_description.key for entity in new)
        if new:
            async_add_entities(new)

    _add_device_sensors()
    entry.async_on_unload(coordinator.async_add_listener(_add_device_sensors))


class TrafficSensor(SnmpInterfaceEntity, SensorEntity):
    """Traffic of an interface in one direction."""

    entity_description: TrafficDescription

    def __init__(self, coordinator: SnmpCoordinator, description: TrafficDescription, interface: str) -> None:
        """Initialize."""
        super().__init__(coordinator, description.key, interface)
        self.entity_description = description
        if description in RATES:
            # Nothing is connected: no rate to record.
            self._attr_entity_registry_enabled_default = self.interface is not None and self.interface.up

    @property
    def native_value(self) -> float | None:
        """Value at the last poll."""
        traffic = self.coordinator.traffic.get(self._key, {}).get(self.entity_description.direction)
        if traffic is None or traffic.raw is None:
            return None
        return self.entity_description.value(traffic)


class InterfaceSensor(SnmpInterfaceEntity, SensorEntity):
    """Speed or errors of an interface."""

    entity_description: InterfaceDescription

    def __init__(self, coordinator: SnmpCoordinator, description: InterfaceDescription, interface: str) -> None:
        """Initialize."""
        super().__init__(coordinator, description.key, interface)
        self.entity_description = description

    @property
    def native_value(self) -> int | None:
        """Value at the last poll."""
        return self.entity_description.value(self.interface) if self.interface else None


class DeviceSensor(SnmpEntity, SensorEntity):
    """Value of the device."""

    entity_description: DeviceDescription

    def __init__(self, coordinator: SnmpCoordinator, description: DeviceDescription) -> None:
        """Initialize."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | datetime | None:
        """Value at the last poll."""
        return self.entity_description.value(self.coordinator)


class ProfileSensor(SnmpEntity, SensorEntity):
    """Sensor described by a profile."""

    def __init__(self, coordinator: SnmpCoordinator, sensor: dict[str, Any]) -> None:
        """Initialize."""
        key = f"profile_{sensor['key']}"
        super().__init__(coordinator, key)
        self._sensor = sensor
        self.entity_description = SensorEntityDescription(
            key=key,
            name=sensor["name"],
            icon=sensor.get("icon"),
            native_unit_of_measurement=sensor.get("unit"),
            device_class=sensor.get("device_class"),
            state_class=sensor.get("state_class"),
            suggested_display_precision=sensor.get("precision"),
        )

    @property
    def native_value(self) -> str | float | None:
        """Value at the last poll: named, scaled, or as it is."""
        if (raw := self.coordinator.data.extra.get(self._sensor["key"])) is None:
            return None
        if values := self._sensor.get("values"):
            return values.get(text(raw), text(raw))
        # An average is already a number.
        value = raw if isinstance(raw, float) else number(raw)
        if value is None:
            # Some agents give their numbers as text.
            shown = text(raw)
            if not (self._sensor.get("unit") or self._sensor.get("state_class")):
                return shown
            try:
                value = float(shown)
            except ValueError:
                return None
        scaled = value * self._sensor.get("scale", 1)
        return round(scaled, 6) if isinstance(scaled, float) else scaled
