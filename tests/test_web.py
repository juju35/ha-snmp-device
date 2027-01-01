"""The link to the admin page of the device."""

from __future__ import annotations

from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.snmp_device import web as module

from .conftest import HOST, FakeSwitch

# Before the fixture replaces it.
ANSWERS = module._async_answers


def _link(hass: HomeAssistant, entry: MockConfigEntry) -> str | None:
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    return device.configuration_url


@pytest.mark.parametrize(
    ("ports", "expected"),
    [({80}, f"http://{HOST}"), ({443}, f"https://{HOST}"), ({80, 443}, f"http://{HOST}"), (set(), None)],
)
async def test_link(
    hass: HomeAssistant,
    switch: FakeSwitch,
    entry: MockConfigEntry,
    web: set[int],
    ports: set[int],
    expected: str | None,
) -> None:
    """The page that answers, and no link without one."""
    web |= ports
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _link(hass, entry) == expected


async def test_link_kept_or_dropped(
    hass: HomeAssistant, switch: FakeSwitch, entry: MockConfigEntry, web: set[int]
) -> None:
    """A page that does not answer once keeps its link, unless the address changed."""
    web.add(80)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    web.clear()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _link(hass, entry) == f"http://{HOST}"
    hass.config_entries.async_update_entry(entry, data={**entry.data, "host": "192.168.1.21"})
    await hass.async_block_till_done()
    assert _link(hass, entry) is None


async def test_ipv6(hass: HomeAssistant, web: set[int]) -> None:
    """An IPv6 address goes between brackets."""
    web.add(80)
    assert await module.async_admin_page(hass, "none", "fd00::20") == "http://[fd00::20]"


async def test_port() -> None:
    """An open port, closed again at once; a closed one; one that never answers."""
    writer = Mock(wait_closed=AsyncMock())
    with patch("asyncio.open_connection", AsyncMock(return_value=(None, writer))):
        assert await ANSWERS(HOST, 80)
    writer.close.assert_called_once()
    for error in (ConnectionRefusedError, TimeoutError, UnicodeError):
        with patch("asyncio.open_connection", AsyncMock(side_effect=error)):
            assert not await ANSWERS(HOST, 80)
