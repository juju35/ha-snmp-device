"""Entities, restarts, options, and the takeover of the YAML sensors."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pysnmp.proto.rfc1902 import Gauge32, Integer, ObjectIdentifier
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.snmp_device import device as mib
from custom_components.snmp_device.client import SnmpAuthError
from custom_components.snmp_device.const import DOMAIN

from .conftest import GIGABYTE, HOST, FakeSwitch

YAML = "custom_components.snmp_device.yaml_sensors.async_hass_config_yaml"


@pytest.fixture(autouse=True)
def frozen(freezer: Any) -> None:
    """The polls are 30 s apart, whatever the time the tests take."""
    freezer.move_to("2027-01-15 12:00:00+00:00")


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _poll(hass: HomeAssistant, freezer: Any, seconds: int = 30) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state.state


async def test_device_and_entities(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry) -> None:
    """One device, with the entities of the chosen ports."""
    await _setup(hass, entry)
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert (device.name, device.manufacturer, device.model, device.sw_version) == ("Switch", "Netgear", "TS-8", "1.0.4")
    assert _state(hass, "binary_sensor.switch_port_1") == "on"
    assert _state(hass, "binary_sensor.switch_online") == "on"
    assert _state(hass, "sensor.switch_port_1_received") == str(GIGABYTE)
    assert _state(hass, "sensor.switch_port_3_sent") == str(6 * GIGABYTE)
    attributes = hass.states.get("binary_sensor.switch_port_3").attributes
    assert (attributes["interface"], attributes["alias"], attributes["speed_mbps"]) == ("g3", "Office", 1000)
    assert hass.states.get("binary_sensor.switch_port_2") is None
    assert hass.states.get("sensor.switch_cpu_usage") is None
    registry = er.async_get(hass)
    assert registry.async_get("sensor.switch_port_1_speed").disabled
    assert registry.async_get("sensor.switch_uptime").disabled
    assert hass.states.get("sensor.switch_last_restart") is not None


async def test_rate_and_restart_of_the_switch(
    hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, freezer: Any
) -> None:
    """The rate between two polls, and a total that keeps going up after a restart."""
    await _setup(hass, entry)
    started = _state(hass, "sensor.switch_last_restart")
    switch.traffic(30, g1=30_000_000)
    await _poll(hass, freezer)
    assert float(_state(hass, "sensor.switch_port_1_receive_rate")) == 1000
    assert _state(hass, "sensor.switch_port_1_received") == str(GIGABYTE + 30_000_000)
    assert _state(hass, "sensor.switch_last_restart") == started
    switch.uptime, switch.ports["g1"]["in"] = 10, 500
    await _poll(hass, freezer)
    assert _state(hass, "sensor.switch_port_1_received") == str(GIGABYTE + 30_000_500)
    assert _state(hass, "sensor.switch_port_1_receive_rate") == "unknown"
    assert _state(hass, "sensor.switch_last_restart") != started


async def test_32_bit_wrap(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, freezer: Any) -> None:
    """Without 64-bit counters, a wrap loses nothing."""
    switch.wide = False
    switch.ports["g1"]["in"] = 2**32 - 1000
    await _setup(hass, entry)
    switch.traffic(30, g1=3000)
    await _poll(hass, freezer)
    assert _state(hass, "sensor.switch_port_1_received") == str(2**32 + 2000)


async def test_ports_followed_by_name(
    hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, freezer: Any
) -> None:
    """The indexes of the interfaces change with a restart: each port keeps its own total."""
    await _setup(hass, entry)
    switch.first_index = 50
    switch.traffic(30, g1=10, g3=20)
    await _poll(hass, freezer)
    assert _state(hass, "sensor.switch_port_1_received") == str(GIGABYTE + 10)
    assert _state(hass, "sensor.switch_port_3_received") == str(3 * GIGABYTE + 20)


async def test_silent_then_back(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, freezer: Any) -> None:
    """Off: unavailable but for Online. The traffic of the gap is counted, without a rate."""
    await _setup(hass, entry)
    switch.turn_off()
    await _poll(hass, freezer)
    assert _state(hass, "sensor.switch_port_1_received") == "unavailable"
    assert _state(hass, "binary_sensor.switch_online") == "off"
    switch.error = None
    switch.traffic(330, g1=1000)
    await _poll(hass, freezer, 300)
    assert _state(hass, "sensor.switch_port_1_received") == str(GIGABYTE + 1000)
    assert _state(hass, "sensor.switch_port_1_receive_rate") == "unknown"


async def test_restart_of_home_assistant(
    hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, freezer: Any
) -> None:
    """The total is saved: a switch restarted meanwhile does not bring it back to zero."""
    await _setup(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    switch.uptime, switch.ports["g1"]["in"] = 60, 700
    freezer.tick(timedelta(minutes=10))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _state(hass, "sensor.switch_port_1_received") == str(GIGABYTE + 700)


async def test_restart_during_a_long_stop(
    hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, freezer: Any
) -> None:
    """The switch restarted while Home Assistant was off, and has been on for longer than before."""
    switch.uptime = 3600
    await _setup(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    switch.uptime, switch.ports["g1"]["in"] = 4 * 3600, GIGABYTE + 5
    freezer.tick(timedelta(hours=5))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _state(hass, "sensor.switch_port_1_received") == str(2 * GIGABYTE + 5)


async def test_port_missing_after_a_restart(
    hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, freezer: Any
) -> None:
    """Its first reading after the restart is not taken for a wrap."""
    switch.wide = False
    switch.ports["g1"]["in"] = 3 * GIGABYTE
    await _setup(hass, entry)
    first = switch.ports.pop("g1")
    switch.uptime = 5
    await _poll(hass, freezer)
    assert _state(hass, "sensor.switch_port_1_received") == "unavailable"
    switch.ports = {"g1": first | {"in": 1000}, **switch.ports}
    switch.uptime = 35
    await _poll(hass, freezer)
    assert _state(hass, "sensor.switch_port_1_received") == str(3 * GIGABYTE + 1000)


async def test_failing_tables(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, freezer: Any) -> None:
    """Without the names, the poll is lost; without the counters, only the traffic waits."""
    await _setup(hass, entry)
    switch.broken = {mib.IF_NAME}
    await _poll(hass, freezer)
    assert _state(hass, "binary_sensor.switch_port_1") == "unavailable"
    switch.broken = {mib.IF_IN_ERRORS, mib.IF_HC_IN_OCTETS, mib.IF_IN_OCTETS}
    await _poll(hass, freezer)
    assert _state(hass, "binary_sensor.switch_port_1") == "on"
    assert _state(hass, "sensor.switch_port_1_received") == str(GIGABYTE)
    switch.broken = set()
    switch.traffic(90, g1=300)
    await _poll(hass, freezer)
    assert _state(hass, "sensor.switch_port_1_received") == str(GIGABYTE + 300)


async def test_few_requests(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, freezer: Any) -> None:
    """All the tables of a poll are read at once, with 32-bit counters too."""
    switch.wide = False
    await _setup(hass, entry)
    switch.tables = 0
    await _poll(hass, freezer)
    assert switch.tables == 1


async def test_address_looked_up_after_a_silence(
    hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, freezer: Any
) -> None:
    """And the client is closed with the entry."""
    await _setup(hass, entry)
    await _poll(hass, freezer)
    assert switch.resolved == 0
    switch.turn_off()
    await _poll(hass, freezer)
    switch.error = None
    await _poll(hass, freezer)
    await _poll(hass, freezer)
    assert switch.resolved == 1
    await hass.config_entries.async_unload(entry.entry_id)
    assert switch.closed == 1


async def test_setup_retried_then_credentials_refused(
    hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry
) -> None:
    """Silent at startup: retried. Credentials refused: asked again."""
    switch.turn_off()
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    switch.error = SnmpAuthError("Wrong digest")
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert [flow["context"]["source"] for flow in hass.config_entries.flow.async_progress()] == [SOURCE_REAUTH]


async def test_options_remove_entities(
    hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, freezer: Any
) -> None:
    """A port no longer chosen takes its entities away, and so do the periods."""
    await _setup(hass, entry)
    hass.config_entries.async_update_entry(entry, options={"interfaces": ["g1"], "periods": True, "scan_interval": 30})
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get("sensor.switch_port_3_received") is None
    switch.traffic(30, g1=2_000_000_000)
    await _poll(hass, freezer)
    assert float(_state(hass, "sensor.switch_port_1_received_today")) == 2
    assert float(_state(hass, "sensor.switch_port_1_received_this_month")) == 2
    hass.config_entries.async_update_entry(entry, options={"interfaces": ["g1"], "periods": False, "scan_interval": 30})
    await hass.async_block_till_done()
    assert registry.async_get("sensor.switch_port_1_received_today") is None
    assert registry.async_get("sensor.switch_port_1_received") is not None


async def test_cpu_and_memory(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry) -> None:
    """Read from HOST-RESOURCES-MIB, and not twice when the profile of the maker has them too."""
    switch.object_id = "1.3.6.1.4.1.171.10.1"
    switch.extra = {
        f"{mib.HR_PROCESSOR_LOAD}.1": Integer(10),
        f"{mib.HR_PROCESSOR_LOAD}.2": Integer(20),
        f"{mib.HR_STORAGE_TYPE}.65536": ObjectIdentifier(mib.HR_STORAGE_RAM),
        f"{mib.HR_STORAGE_SIZE}.65536": Gauge32(200),
        f"{mib.HR_STORAGE_USED}.65536": Gauge32(50),
        "1.3.6.1.4.1.171.12.1.1.6.3.0": Integer(99),
    }
    await _setup(hass, entry)
    assert _state(hass, "sensor.switch_cpu_usage") == "15.0"
    assert _state(hass, "sensor.switch_memory_usage") == "25.0"
    assert hass.states.get("sensor.switch_cpu_usage_2") is None


def _yaml(*names: str) -> dict[str, Any]:
    oids = {"In": mib.IF_IN_OCTETS, "Out": mib.IF_OUT_OCTETS}
    return {
        "sensor": [
            {"platform": "snmp", "host": HOST, "name": name, "baseoid": f"{oids[name.split()[-1]]}.1"} for name in names
        ]
    }


async def test_takeover(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, freezer: Any) -> None:
    """The YAML sensors first stay, then leave their entity IDs and go on from their last values."""
    old = {"received": "sensor.old_switch_port_1_in", "sent": "sensor.old_switch_port_1_out"}
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, data={**entry.data, "takeover": {"g1": old}})
    hass.states.async_set(old["received"], "5000")
    hass.states.async_set(old["sent"], "7000")
    issues = ir.async_get(hass)
    issue = (DOMAIN, f"remove_yaml_{entry.entry_id}")

    with patch(YAML, return_value=_yaml("Old switch - Port 1 In", "Old switch - Port 1 Out")):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert _state(hass, "sensor.switch_port_1_received") == str(GIGABYTE)
        assert issues.async_get_issue(*issue) is not None
        switch.traffic(30, g1=100)
        hass.states.async_set(old["received"], "5100")
        await _poll(hass, freezer)
        hass.states.async_set(old["received"], "unavailable")
        switch.traffic(30, g1=11)
        await _poll(hass, freezer)
        # Still there after a restart: still waiting.
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get("sensor.switch_port_1_received") is not None

    # Removed from the files, but Home Assistant has not restarted yet: the states are still there.
    with patch(YAML, return_value={}):
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert issues.async_get_issue(*issue) is not None

        await hass.config_entries.async_unload(entry.entry_id)
        for entity_id in old.values():
            hass.states.async_remove(entity_id)
        switch.traffic(30, g1=9)
        freezer.tick(timedelta(seconds=30))
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert issues.async_get_issue(*issue) is None
    assert _state(hass, old["received"]) == "5120"
    assert _state(hass, old["sent"]) == "7000"
    assert hass.states.get("sensor.switch_port_1_received") is None

    # Done once: a name changed later by the user stays.
    er.async_get(hass).async_update_entity(old["received"], new_entity_id="sensor.renamed")
    await hass.async_block_till_done()
    with patch(YAML, side_effect=AssertionError):
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert _state(hass, "sensor.renamed") == "5120"


async def test_remove(
    hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, hass_storage: dict[str, Any]
) -> None:
    """The saved totals go with the device."""
    await _setup(hass, entry)
    key = f"{DOMAIN}.{entry.entry_id}"
    assert hass_storage[key]["data"]["traffic"]["g1"]["received"]["total"] == GIGABYTE
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage
