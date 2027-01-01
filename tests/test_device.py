"""The MAC address that identifies a device."""

from __future__ import annotations

from typing import Any

import pytest
from pysnmp.proto.rfc1902 import Integer, OctetString

from custom_components.snmp_device import device as mib
from custom_components.snmp_device.device import async_read_identity

CARD = "9009d0112233"
CONTAINER = "0242aabbccdd"
TUNNEL = "000c29112233"


class Tables:
    """Interfaces, by MAC address and type."""

    def __init__(self, *interfaces: tuple[str, int]) -> None:
        self.interfaces = interfaces

    async def get(self, _oids: list[str]) -> dict[str, Any]:
        return {}

    async def table(self, _columns: list[str]) -> dict[str, dict[str, Any]]:
        rows = list(enumerate(self.interfaces, 1))
        return {
            mib.IF_MAC: {str(index): OctetString(bytes.fromhex(mac)) for index, (mac, _) in rows},
            mib.IF_TYPE: {str(index): Integer(kind) for index, (_, kind) in rows},
        }


@pytest.mark.parametrize(
    ("interfaces", "expected"),
    [
        ([("", 24), (CONTAINER, 6), (CARD, 6)], CARD),  # a NAS with containers
        ([(TUNNEL, 131), (CARD, 6)], CARD),
        ([(TUNNEL, 131)], TUNNEL),
        ([("000000000000", 6), (CONTAINER, 6), ("021111111111", 6)], CONTAINER),  # a container: its first card
        ([("", 24)], None),
    ],
)
async def test_mac_address(interfaces: list[tuple[str, int]], expected: str | None) -> None:
    """Never one that is made up at each start, when there is another."""
    mac = (await async_read_identity(Tables(*interfaces))).mac
    assert (mac.replace(":", "") if mac else None) == expected
