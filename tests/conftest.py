"""Fixtures: a fake 8-port switch answering SNMP requests, and a config entry for it."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any
from unittest.mock import patch

import pytest
from pysnmp.proto.rfc1902 import Counter32, Counter64, Gauge32, Integer, ObjectIdentifier, OctetString, TimeTicks
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.snmp_device import device as mib
from custom_components.snmp_device.client import SnmpError
from custom_components.snmp_device.const import DOMAIN

HOST = "192.168.1.20"
MAC = "aa:bb:cc:00:00:01"
GIGABYTE = 10**9


class FakeSwitch:
    """An agent: 8 ports g1…g8 (up: 1 and 3) and a VLAN interface."""

    def __init__(self) -> None:
        self.error: Exception | None = None
        self.uptime = 1_000_000.0
        self.wide = True
        self.first_index = 1
        self.ports = {f"g{n}": {"in": n * GIGABYTE, "out": n * 2 * GIGABYTE, "up": n in (1, 3)} for n in range(1, 9)}
        self.bridge = True
        self.identity = True
        self.mac = bytes.fromhex(MAC.replace(":", ""))
        self.object_id = "1.3.6.1.4.1.4526.100.1"
        self.extra: dict[str, Any] = {}
        self.clients: list[dict[str, Any]] = []
        # Columns it fails to give, and what it was asked.
        self.broken: set[str] = set()
        self.tables = self.resolved = self.closed = 0

    def _objects(self) -> dict[str, Any]:
        oids: dict[str, Any] = {
            mib.SYS_DESCR: OctetString("Test switch"),
            mib.SYS_OBJECT_ID: ObjectIdentifier(self.object_id),
            mib.SYS_NAME: OctetString("Living room switch"),
            mib.SYS_UPTIME: TimeTicks(int(self.uptime * 100) % 2**32),
        }
        if self.identity:
            oids |= {
                f"{mib.ENT_CLASS}.1": Integer(3),
                f"{mib.ENT_MODEL}.1": OctetString("TS-8"),
                f"{mib.ENT_SOFTWARE}.1": OctetString("1.0.4"),
            }
        if self.mac:
            oids[mib.BRIDGE_MAC] = OctetString(self.mac)
        names = [*self.ports, "vlan1"]
        for index, name in enumerate(names, self.first_index):
            port = self.ports.get(name, {"in": 5, "out": 6, "up": True})
            oids |= {
                f"{mib.IF_NAME}.{index}": OctetString(name),
                f"{mib.IF_DESCR}.{index}": OctetString(f"Interface {name}"),
                f"{mib.IF_TYPE}.{index}": Integer(6 if name in self.ports else 53),
                f"{mib.IF_ALIAS}.{index}": OctetString("Office" if name == "g3" else ""),
                f"{mib.IF_ADMIN_STATUS}.{index}": Integer(1),
                f"{mib.IF_OPER_STATUS}.{index}": Integer(1 if port["up"] else 2),
                f"{mib.IF_SPEED}.{index}": Gauge32(1_000_000_000 if port["up"] else 0),
                f"{mib.IF_IN_OCTETS}.{index}": Counter32(port["in"] % 2**32),
                f"{mib.IF_OUT_OCTETS}.{index}": Counter32(port["out"] % 2**32),
                f"{mib.IF_IN_ERRORS}.{index}": Counter32(0),
                f"{mib.IF_OUT_ERRORS}.{index}": Counter32(0),
            }
            if self.wide:
                oids |= {
                    f"{mib.IF_HC_IN_OCTETS}.{index}": Counter64(port["in"]),
                    f"{mib.IF_HC_OUT_OCTETS}.{index}": Counter64(port["out"]),
                    f"{mib.IF_HIGH_SPEED}.{index}": Gauge32(1000 if port["up"] else 0),
                }
            if self.bridge and name in self.ports:
                oids[f"{mib.BRIDGE_PORT_INDEX}.{name[1:]}"] = Integer(index)
        return oids | self.extra

    async def create(self, _hass: Any, data: dict[str, Any]) -> FakeSwitch:
        """Stand for SnmpClient.async_create."""
        self.clients.append(dict(data))
        return self

    async def get(self, oids: list[str]) -> dict[str, Any]:
        if self.error:
            raise self.error
        objects = self._objects()
        return {oid: objects[oid] for oid in oids if oid in objects}

    async def table(self, columns: list[str]) -> dict[str, dict[str, Any]]:
        if self.error:
            raise self.error
        objects = self._objects().items()
        self.tables += 1
        return {
            base: {oid[len(base) + 1 :]: value for oid, value in objects if oid.startswith(f"{base}.")}
            for base in columns
            if base not in self.broken
        }

    async def async_resolve(self) -> None:
        self.resolved += 1

    def close(self) -> None:
        self.closed += 1

    def turn_off(self) -> None:
        self.error = SnmpError("No SNMP response received before timeout")

    def traffic(self, seconds: float, **received: int) -> None:
        """Let time go by, with this many bytes received on each port."""
        self.uptime += seconds
        for name, count in received.items():
            self.ports[name]["in"] += count


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/snmp_device."""


@pytest.fixture(autouse=True)
def web() -> Generator[set[int]]:
    """Ports open on the device for its admin page: none, and no connection made."""
    ports: set[int] = set()

    async def answers(_host: str, port: int) -> bool:
        return port in ports

    with patch("custom_components.snmp_device.web._async_answers", answers):
        yield ports


@pytest.fixture
def switch() -> Generator[FakeSwitch]:
    """Replace the SNMP client by the fake switch."""
    fake = FakeSwitch()
    with patch("custom_components.snmp_device.client.SnmpClient.async_create", fake.create):
        yield fake


@pytest.fixture
def entry() -> MockConfigEntry:
    """A configured switch, with two ports."""
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=MAC,
        title="Switch",
        data={"host": HOST, "port": 161, "version": "2c", "community": "secret-community"},
        options={"interfaces": ["g1", "g3"], "scan_interval": 30, "periods": False},
    )
