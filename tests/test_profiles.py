"""The catalogue: every file is valid, and the sensors that come out of it."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components.sensor import DEVICE_CLASS_UNITS, SensorDeviceClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pysnmp.proto.rfc1902 import Gauge32, Integer, OctetString, TimeTicks
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.snmp_device import profiles
from custom_components.snmp_device.device import number
from custom_components.snmp_device.profiles import PROFILE_SCHEMA, async_profile

from .conftest import FakeSwitch

SHIPPED = Path(profiles.__file__).parent / "profiles"
FILES = sorted(SHIPPED.glob("*.yaml"))
E = "1.3.6.1.4.1"


async def _states(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry) -> dict[str, str]:
    """State of the sensors of the device, without those of the ports."""
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={"interfaces": []})
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    states = {state.entity_id.removeprefix("sensor.switch_"): state.state for state in hass.states.async_all("sensor")}
    del states["last_restart"]
    return states


def test_every_file_is_valid(caplog: pytest.LogCaptureFixture) -> None:
    """Nothing ignored, and units that Home Assistant accepts."""
    loaded = profiles._load(SHIPPED)
    assert len(loaded) == len(FILES)
    assert "ignored" not in caplog.text
    for profile in loaded:
        for sensor in profile["sensors"]:
            device_class = sensor.get("device_class")
            if device_class:
                assert sensor.get("unit") in DEVICE_CLASS_UNITS[SensorDeviceClass(device_class)], sensor
            if "table" not in sensor:
                assert sensor["oid"].endswith(".0") or sensor["key"] == "load", sensor
            # Same key, same name: a more precise profile replaces the sensor of another one.
            assert re.fullmatch(r"[A-Z][\w ()]+", sensor["name"].replace("PoE", "Poe"), re.ASCII), sensor


def test_readme_lists_every_profile() -> None:
    """The catalogue of the README follows the files."""
    readme = (SHIPPED.parents[2] / "README.md").read_text(encoding="utf-8")
    for path in FILES:
        assert f"`{path.stem}`" in readme, path.stem


async def test_netgear(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry) -> None:
    """Smart switch: its own branch, the hottest sensor, PoE in milliwatts, and its identity."""
    switch.identity = False
    switch.extra = {
        f"{E}.4526.11.43.1.8.1.5.1.0": Integer(41),
        f"{E}.4526.11.43.1.8.1.5.1.1": Integer(47),
        f"{E}.4526.11.1.1.1.3.0": OctetString("GS728TPP"),
        f"{E}.4526.11.1.1.1.13.0": OctetString("6.0.0.45"),
        "1.3.6.1.2.1.105.1.3.1.1.2.1": Gauge32(190),
        "1.3.6.1.2.1.105.1.3.1.1.4.1": Gauge32(23400),
    }
    assert await _states(hass, switch, entry) == {"temperature": "47", "poe_power": "23.4", "poe_budget": "190.0"}
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert (device.manufacturer, device.model, device.sw_version) == ("Netgear", "GS728TPP", "6.0.0.45")


async def test_apc(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry) -> None:
    """The maker's objects win over the standard ones, which fill in what is missing."""
    ups, standard = f"{E}.318.1.1.1", "1.3.6.1.2.1.33.1"
    switch.object_id = f"{E}.318.1.3.27"
    switch.extra = {
        f"{ups}.2.2.1.0": Gauge32(98),
        f"{ups}.2.2.3.0": TimeTicks(270000),
        f"{ups}.2.2.2.0": Gauge32(255),  # no sensor
        f"{ups}.4.1.1.0": Integer(3),
        f"{standard}.2.4.0": Integer(1),
        f"{standard}.4.4.1.5.1": Integer(12),
        f"{E}.318.1.1.26.4.3.1.5.1": Integer(-1),
    }
    states = await _states(hass, switch, entry)
    assert states == {"battery_charge": "98", "battery_runtime": "45.0", "output_source": "battery", "load": "12"}


async def test_linux_load_given_as_text(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry) -> None:
    """Net-SNMP gives the load as a string."""
    switch.object_id = f"{E}.8072.3.2.10"
    switch.extra = {f"{E}.2021.10.1.3.1": OctetString("0.19"), f"{E}.6574.1.1.0": Integer(2)}
    assert await _states(hass, switch, entry) == {"load_1_min": "0.19", "system_status": "failed"}


async def test_average(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry) -> None:
    """Several processors: their average."""
    switch.object_id = f"{E}.9.1.516"
    switch.extra = {f"{E}.9.9.109.1.1.1.1.8.{index}": Gauge32(load) for index, load in ((1, 10), (2, 15))}
    assert await _states(hass, switch, entry) == {"cpu_usage": "12.5"}


def test_number_given_as_text() -> None:
    """The fans of some switches."""
    assert number(OctetString("3200")) == 3200
    assert number(OctetString("0.19")) is None
    assert number(None) is None


async def test_order_of_the_profiles(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> None:
    """The user's files first, then the longest prefix; 1.5 does not match 1.55."""

    def _profile(name: str, match: Any) -> dict[str, Any]:
        sensor = {"key": "temperature", "name": name, "oid": "1.1"}
        return PROFILE_SCHEMA({"match": match, "model": name, "sensors": sensor})

    own = [_profile("user", "1.3")]
    ours = [_profile("wide", "1.3.5"), _profile("precise", [".1.3.5.1", "1.9"]), _profile("other", "1.3.55")]
    monkeypatch.setattr(profiles, "_load", lambda folder: ours if folder == SHIPPED else own)
    profile = await async_profile(hass, "1.3.5.1.7")
    assert [sensor["name"] for sensor in profile.candidates["temperature"]] == ["user", "precise", "wide"]
    assert profile.model == "user"


async def test_broken_profile_ignored(hass: HomeAssistant, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A file with an error does not stop the others."""
    (tmp_path / "a.yaml").write_text("match: nothing\n")
    (tmp_path / "b.yaml").write_text("match: 1.3.6.1.4.1.5\n")
    (tmp_path / "c.yaml").write_text("- a list\n")
    loaded = await hass.async_add_executor_job(profiles._load, tmp_path)
    assert [profile["match"] for profile in loaded] == [["1.3.6.1.4.1.5"]]
    assert "a.yaml ignored" in caplog.text
    assert "c.yaml ignored" in caplog.text
    assert await hass.async_add_executor_job(profiles._load, tmp_path / "absent") == []
