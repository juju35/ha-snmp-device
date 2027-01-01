"""Profiles: the sensors of a model, read from its own objects. YAML files, here and in <config>/snmp_device/."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components.sensor import DEVICE_CLASSES_SCHEMA, STATE_CLASSES_SCHEMA
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.util.yaml import load_yaml_dict

from .const import MAX_PROFILE_SIZE, PROFILE_FOLDER

_LOGGER = logging.getLogger(__name__)

OID = vol.All(cv.string, lambda value: value.strip().lstrip("."), vol.Match(r"^\d+(\.\d+)+$"))
TABLES = ("first", "max", "sum", "average")
INFO = ("model", "firmware", "serial")
SENSOR_SCHEMA = vol.Schema(
    {
        vol.Required("key"): cv.slug,
        vol.Required("name"): cv.string,
        vol.Required("oid"): OID,
        vol.Optional("unit"): cv.string,
        vol.Optional("device_class"): DEVICE_CLASSES_SCHEMA,
        vol.Optional("state_class"): STATE_CLASSES_SCHEMA,
        vol.Optional("icon"): cv.icon,
        vol.Optional("scale"): vol.Coerce(float),
        vol.Optional("precision"): vol.All(vol.Coerce(int), vol.Range(0, 6)),
        vol.Optional("values"): {vol.Coerce(str): cv.string},
        # The OID is a column of a table: one value for all its rows.
        vol.Optional("table"): vol.In(TABLES),
        # What the device answers when it does not have the value.
        vol.Optional("ignore", default=[]): vol.All(cv.ensure_list, [vol.Coerce(str)]),
    }
)
PROFILE_SCHEMA = vol.Schema(
    {
        vol.Optional("name"): cv.string,
        vol.Required("match"): vol.All(cv.ensure_list, [OID]),
        vol.Optional("manufacturer"): cv.string,
        vol.Optional("model"): cv.string,
        vol.Optional("info", default={}): {vol.In(INFO): vol.All(cv.ensure_list, [OID])},
        vol.Optional("sensors", default=[]): vol.All(cv.ensure_list, [SENSOR_SCHEMA]),
    }
)


@dataclass(slots=True)
class Profile:
    """What the profiles that match a device add to it."""

    # By key, the descriptions of a sensor, best first: the first one that the device answers is kept.
    candidates: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # Objects that hold the model, the firmware and the serial number, best first.
    info: dict[str, list[str]] = field(default_factory=dict)
    manufacturer: str | None = None
    model: str | None = None


def _load(folder: Path) -> list[dict[str, Any]]:
    profiles = []
    for path in sorted(folder.glob("*.yaml")):
        try:
            if path.stat().st_size > MAX_PROFILE_SIZE:
                raise HomeAssistantError("file too large")
            profiles.append(PROFILE_SCHEMA(load_yaml_dict(str(path))))
        except (vol.Invalid, HomeAssistantError, OSError) as err:
            _LOGGER.warning("Profile %s ignored: %s", path, err)
    return profiles


def _precision(profile: dict[str, Any], object_id: str) -> int:
    """Length of the prefix that matches the device, 0 when none does."""
    return max((len(prefix) for prefix in profile["match"] if f"{object_id}.".startswith(f"{prefix}.")), default=0)


async def async_profile(hass: HomeAssistant, object_id: str) -> Profile:
    """Sensors for a sysObjectID: the user's files first, then ours, the most precise first."""
    result = Profile()
    for folder in (Path(hass.config.path(PROFILE_FOLDER)), Path(__file__).parent / "profiles"):
        profiles = await hass.async_add_executor_job(_load, folder)
        matching = [profile for profile in profiles if _precision(profile, object_id)]
        for profile in sorted(matching, key=lambda item: _precision(item, object_id), reverse=True):
            for sensor in profile["sensors"]:
                result.candidates.setdefault(sensor["key"], []).append(sensor)
            for name, oids in profile["info"].items():
                result.info.setdefault(name, []).extend(oids)
            result.manufacturer = result.manufacturer or profile.get("manufacturer")
            result.model = result.model or profile.get("model")
    return result
