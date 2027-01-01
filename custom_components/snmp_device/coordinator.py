"""Polls of a device, and what must survive a restart: the traffic totals."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .client import SnmpAuthError, SnmpClient, SnmpError
from .const import (
    CONF_INTERFACES,
    CONF_SCAN_INTERVAL,
    CONF_TAKEOVER,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    IDENTITY_INTERVAL,
    SAVE_DELAY,
    STORAGE_VERSION,
)
from .device import DeviceReader, Identity, Reading, async_complete_identity, async_read_identity
from .profiles import Profile, async_profile
from .traffic import Traffic, has_restarted

_LOGGER = logging.getLogger(__name__)

DIRECTIONS = ("received", "sent")
# Past this many intervals without an answer, the traffic is an average over the gap: no rate.
RATE_GAP = 3
# The start time worked out from the uptime moves by a few seconds: kept within this margin.
START_MARGIN = timedelta(seconds=60)

type SnmpConfigEntry = ConfigEntry[SnmpCoordinator]


def store_for(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Saved totals of a device."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")


class SnmpCoordinator(DataUpdateCoordinator[Reading]):
    """Polls one device and counts its traffic."""

    config_entry: SnmpConfigEntry

    def __init__(self, hass: HomeAssistant, entry: SnmpConfigEntry, client: SnmpClient) -> None:
        """Initialize for a config entry."""
        interval = timedelta(seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        super().__init__(hass, _LOGGER, config_entry=entry, name=entry.title, update_interval=interval)
        self._client = client
        self._reader = DeviceReader(client)
        self._store = store_for(hass, entry.entry_id)
        self._saved_at: datetime | None = None
        self._identity_at: datetime | None = None
        self._read_at: datetime | None = None
        self._uptime: float | None = None
        self.identity = Identity()
        self.profile = Profile()
        self.started: datetime | None = None
        self.traffic: dict[str, dict[str, Traffic]] = {}
        # YAML sensors still to be taken over: interface → direction → entity ID.
        self.takeover: dict[str, dict[str, str]] = {}

    @property
    def interfaces(self) -> list[str]:
        """Interfaces chosen by the user."""
        return self.config_entry.options.get(CONF_INTERFACES, [])

    @property
    def profile_sensors(self) -> dict[str, dict[str, Any]]:
        """Sensors of the profiles that the device has."""
        return self._reader.sensors

    async def _async_setup(self) -> None:
        """Read the saved totals, once."""
        saved = await self._store.async_load() or {}
        self.traffic = {
            key: {direction: Traffic.from_dict(data) for direction, data in directions.items()}
            for key, directions in saved.get("traffic", {}).items()
        }
        self._uptime = saved.get("uptime")
        self._read_at = dt_util.parse_datetime(saved.get("read_at") or "")
        if not saved.get("taken_over"):
            self.takeover = dict(self.config_entry.data.get(CONF_TAKEOVER, {}))

    async def _async_update_data(self) -> Reading:
        """One poll."""
        now = dt_util.utcnow()
        try:
            if self._identity_at is None or now - self._identity_at >= IDENTITY_INTERVAL:
                await self._async_identify()
                self._identity_at = now
            reading = await self._reader.async_read()
        except SnmpAuthError as err:
            raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="invalid_auth") from err
        except SnmpError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="no_answer", translation_placeholders={"error": str(err)}
            ) from err
        self._count(reading, now)
        await self._async_save(now)
        return reading

    async def _async_identify(self) -> None:
        identity = await async_read_identity(self._client)
        self.profile = await async_profile(self.hass, identity.object_id)
        await async_complete_identity(self._client, identity, self.profile.info)
        self.identity = identity
        await self._reader.async_probe(self.profile.candidates)
        self._reader.forget()
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(registry, self.config_entry.entry_id):
            if self.identity.firmware and device.sw_version != self.identity.firmware:
                registry.async_update_device(device.id, sw_version=self.identity.firmware)

    def _count(self, reading: Reading, now: datetime) -> None:
        elapsed = None if self._read_at is None else (now - self._read_at).total_seconds()
        if elapsed is not None and elapsed <= 0:
            elapsed = None  # the clock went back
        restarted = has_restarted(self._uptime, reading.uptime, elapsed or 0)
        if restarted:
            self._identity_at = None  # a new firmware, maybe other interfaces
        local = dt_util.as_local(now)
        assert self.update_interval is not None
        longest = self.update_interval.total_seconds() * RATE_GAP
        for key in self.interfaces:
            if (interface := reading.interfaces.get(key)) is None:
                continue
            directions = self.traffic.setdefault(key, {direction: Traffic() for direction in DIRECTIONS})
            for direction, traffic in directions.items():
                if (raw := getattr(interface, direction)) is None:
                    continue
                first = traffic.raw is None
                traffic.update(raw, interface.bits, None if first else elapsed, interface.speed, restarted, local)
                if restarted or (elapsed or 0) > longest:
                    traffic.rate = None
                self._follow_yaml(key, direction, traffic)
        if reading.uptime is not None:
            started = now - timedelta(seconds=reading.uptime)
            # The uptime itself wraps after 497 days: the start time only moves when the device restarted.
            if self.started is None or (restarted and abs(started - self.started) > START_MARGIN):
                self.started = started.replace(microsecond=0)
        self._uptime, self._read_at = reading.uptime, now

    def _follow_yaml(self, key: str, direction: str, traffic: Traffic) -> None:
        """While the YAML sensor is still there, remember its value: the total goes on from it."""
        if (entity_id := self.takeover.get(key, {}).get(direction)) and (state := self.hass.states.get(entity_id)):
            try:
                traffic.follow(int(float(state.state)))
            except (ValueError, OverflowError):
                return  # unknown or unavailable: the last value stays

    @callback
    def async_taken_over(self) -> None:
        """The YAML sensors are replaced: go on from their values."""
        for directions in self.traffic.values():
            for traffic in directions.values():
                traffic.take_over()
        self.takeover = {}
        self._saved_at = None

    def _saved(self) -> dict[str, Any]:
        return {
            "traffic": {
                key: {direction: traffic.as_dict() for direction, traffic in directions.items()}
                for key, directions in self.traffic.items()
                if key in self.interfaces
            },
            "uptime": self._uptime,
            "read_at": self._read_at.isoformat() if self._read_at else None,
            "taken_over": not self.takeover,
        }

    async def _async_save(self, now: datetime) -> None:
        """Every five minutes, and when Home Assistant stops (the delayed save)."""
        if self._saved_at is None or (now - self._saved_at).total_seconds() >= SAVE_DELAY:
            self._saved_at = now
            await self.async_save()
        else:
            self._store.async_delay_save(self._saved, SAVE_DELAY * 2)

    async def async_save(self) -> None:
        """Write the totals now."""
        await self._store.async_save(self._saved())
