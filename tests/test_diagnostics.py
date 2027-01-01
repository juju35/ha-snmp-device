"""Diagnostics: useful, and nothing that identifies the network."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.snmp_device.diagnostics import async_get_config_entry_diagnostics

from .conftest import HOST, MAC, FakeSwitch


async def test_diagnostics(hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry) -> None:
    """The tables are there, the address, the community, the names and the aliases are not."""
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    shown = json.dumps(await async_get_config_entry_diagnostics(hass, entry))
    assert '"key": "g3"' in shown
    for secret in (HOST, MAC, "secret-community", "Office", "Living room"):
        assert secret not in shown
