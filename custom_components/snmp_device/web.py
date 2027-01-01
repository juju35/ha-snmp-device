"""The admin page of a device: its address, when something answers there."""

from __future__ import annotations

import asyncio
from contextlib import suppress

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from yarl import URL

from .const import DOMAIN, WEB_TIMEOUT

# The plain one first: a device that wants the other sends the browser there, often with a certificate of its own.
SCHEMES = {"http": 80, "https": 443}


async def _async_answers(host: str, port: int) -> bool:
    """Whether the port is open: nothing is asked nor sent."""
    try:
        async with asyncio.timeout(WEB_TIMEOUT):
            _, writer = await asyncio.open_connection(host, port)
    except (OSError, ValueError):  # a timeout is an OSError
        return False
    writer.close()
    with suppress(OSError):
        await writer.wait_closed()
    return True


async def async_admin_page(hass: HomeAssistant, entry_id: str, host: str) -> str | None:
    """Address of the admin page; the one known before when the device does not answer this time."""
    answers = await asyncio.gather(*(_async_answers(host, port) for port in SCHEMES.values()))
    for scheme, answer in zip(SCHEMES, answers, strict=True):
        if answer:
            return str(URL.build(scheme=scheme, host=host))
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, entry_id)})
    known = device.configuration_url if device else None
    return known if known and URL(known).host == host else None
