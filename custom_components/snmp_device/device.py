"""What a device says of itself, read from the standard MIBs."""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util

from .client import SnmpClient, SnmpError
from .const import MAX_TEXT

# SNMPv2-MIB
SYS_DESCR = "1.3.6.1.2.1.1.1.0"
SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
SYS_NAME = "1.3.6.1.2.1.1.5.0"
# IF-MIB
IF_DESCR = "1.3.6.1.2.1.2.2.1.2"
IF_TYPE = "1.3.6.1.2.1.2.2.1.3"
IF_SPEED = "1.3.6.1.2.1.2.2.1.5"
IF_MAC = "1.3.6.1.2.1.2.2.1.6"
IF_ADMIN_STATUS = "1.3.6.1.2.1.2.2.1.7"
IF_OPER_STATUS = "1.3.6.1.2.1.2.2.1.8"
IF_IN_OCTETS = "1.3.6.1.2.1.2.2.1.10"
IF_IN_ERRORS = "1.3.6.1.2.1.2.2.1.14"
IF_OUT_OCTETS = "1.3.6.1.2.1.2.2.1.16"
IF_OUT_ERRORS = "1.3.6.1.2.1.2.2.1.20"
IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"
IF_HC_IN_OCTETS = "1.3.6.1.2.1.31.1.1.1.6"
IF_HC_OUT_OCTETS = "1.3.6.1.2.1.31.1.1.1.10"
IF_HIGH_SPEED = "1.3.6.1.2.1.31.1.1.1.15"
IF_ALIAS = "1.3.6.1.2.1.31.1.1.1.18"
# BRIDGE-MIB
BRIDGE_MAC = "1.3.6.1.2.1.17.1.1.0"
BRIDGE_PORT_INDEX = "1.3.6.1.2.1.17.1.4.1.2"
# ENTITY-MIB
ENT_CLASS = "1.3.6.1.2.1.47.1.1.1.1.5"
ENT_SOFTWARE = "1.3.6.1.2.1.47.1.1.1.1.10"
ENT_SERIAL = "1.3.6.1.2.1.47.1.1.1.1.11"
ENT_MODEL = "1.3.6.1.2.1.47.1.1.1.1.13"
# HOST-RESOURCES-MIB
HR_STORAGE_TYPE = "1.3.6.1.2.1.25.2.3.1.2"
HR_STORAGE_SIZE = "1.3.6.1.2.1.25.2.3.1.5"
HR_STORAGE_USED = "1.3.6.1.2.1.25.2.3.1.6"
HR_STORAGE_RAM = "1.3.6.1.2.1.25.2.1.2"
HR_PROCESSOR_LOAD = "1.3.6.1.2.1.25.3.3.1.2"

ETHERNET_TYPES = {6, 62, 69, 117}
CHASSIS = 3
STATUS_UP = 1

# Private enterprise numbers (IANA) of common makers, from sysObjectID.
MAKERS = {
    9: "Cisco",
    11: "HP",
    171: "D-Link",
    318: "APC",
    674: "Dell",
    890: "Zyxel",
    2636: "Juniper",
    4526: "Netgear",
    6574: "Synology",
    11863: "TP-Link",
    12356: "Fortinet",
    14988: "MikroTik",
    24681: "QNAP",
    30065: "Arista",
    41112: "Ubiquiti",
    47196: "Aruba",
}


@dataclass(slots=True)
class Interface:
    """One interface at one reading. key is its name: its index may change when the device restarts."""

    key: str
    index: str
    label: str
    ethernet: bool = False
    up: bool = False
    enabled: bool = True
    alias: str = ""
    speed: int | None = None
    received: int | None = None
    sent: int | None = None
    bits: int = 32
    receive_errors: int | None = None
    send_errors: int | None = None


@dataclass(slots=True)
class Identity:
    """What a device is."""

    name: str = ""
    description: str = ""
    object_id: str = ""
    manufacturer: str | None = None
    model: str | None = None
    firmware: str | None = None
    serial: str | None = None
    mac: str | None = None


@dataclass(slots=True)
class Reading:
    """One poll."""

    # When the counters were read: the clock of the home, and one that never jumps.
    at: datetime
    clock: float
    uptime: float | None = None
    interfaces: dict[str, Interface] = field(default_factory=dict)
    cpu: float | None = None
    memory: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def text(value: Any) -> str:
    """Text of an OCTET STRING, without what cannot be shown."""
    if value is None:
        return ""
    raw = bytes(value) if hasattr(value, "asOctets") else str(value).encode()
    decoded = raw.decode("utf-8", "replace").replace("\x00", "")
    return " ".join("".join(c if c.isprintable() else " " for c in decoded).split())[:MAX_TEXT]


def number(value: Any) -> int | None:
    """Integer of any numeric type, or written as text."""
    try:
        return int(text(value) if hasattr(value, "asOctets") else value)
    except (TypeError, ValueError):
        return None


def mac_address(value: Any) -> str | None:
    """aa:bb:cc:dd:ee:ff, None when it is not a usable address."""
    raw = bytes(value) if hasattr(value, "asOctets") else b""
    # An odd first byte is a group address, not that of a device.
    if len(raw) != 6 or not any(raw) or raw[0] & 1:
        return None
    return ":".join(f"{byte:02x}" for byte in raw)


def _own_mac(addresses: dict[str, Any], types: dict[str, Any]) -> str | None:
    """MAC address that stays the same: of a port, and given by its maker.

    Containers and virtual machines make theirs up (second bit of the first byte), a new one at each start.
    """
    usable = {index: mac for index, value in addresses.items() if (mac := mac_address(value))}
    made = {index: mac for index, mac in usable.items() if not int(mac[:2], 16) & 2}
    ports = [mac for index, mac in made.items() if number(types.get(index)) in ETHERNET_TYPES]
    return min(ports or made.values(), default=None) or next(iter(usable.values()), None)


def maker(object_id: str) -> str | None:
    """Manufacturer of a sysObjectID."""
    match = re.match(r"1\.3\.6\.1\.4\.1\.(\d+)(?:\.|$)", object_id)
    return MAKERS.get(int(match[1])) if match else None


async def async_read_identity(client: SnmpClient) -> Identity:
    """Name, maker, model, firmware and MAC address."""
    values = await client.get([SYS_DESCR, SYS_OBJECT_ID, SYS_NAME, BRIDGE_MAC])
    object_id = str(values.get(SYS_OBJECT_ID, ""))
    identity = Identity(
        name=text(values.get(SYS_NAME)),
        description=text(values.get(SYS_DESCR)),
        object_id=object_id,
        manufacturer=maker(object_id),
        mac=mac_address(values.get(BRIDGE_MAC)),
    )
    classes = (await client.table([ENT_CLASS])).get(ENT_CLASS, {})
    chassis = next((index for index, value in classes.items() if number(value) == CHASSIS), None)
    if chassis is not None:
        columns = {"model": ENT_MODEL, "firmware": ENT_SOFTWARE, "serial": ENT_SERIAL}
        entity = await client.get([f"{oid}.{chassis}" for oid in columns.values()])
        for name, oid in columns.items():
            setattr(identity, name, text(entity.get(f"{oid}.{chassis}")) or None)
    if identity.mac is None:
        tables = await client.table([IF_MAC, IF_TYPE])
        identity.mac = _own_mac(tables.get(IF_MAC, {}), tables.get(IF_TYPE, {}))
    return identity


async def async_complete_identity(client: SnmpClient, identity: Identity, info: dict[str, list[str]]) -> None:
    """Model, firmware and serial number from the maker's own objects, when the standard ones say nothing."""
    missing = {name: oids for name, oids in info.items() if not getattr(identity, name)}
    values = await client.get([oid for oids in missing.values() for oid in oids])
    for name, oids in missing.items():
        setattr(identity, name, next((found for oid in oids if (found := text(values.get(oid)))), None))


def _labels(names: dict[str, str], ethernet: set[str], bridge: dict[str, int]) -> dict[str, str]:
    """« Port 3 » for the ports of a switch, the name of the interface for the others."""
    ports = {index: bridge[index] for index in ethernet if index in bridge}
    if len(ports) != len(ethernet):
        # Without a bridge table: g1, g2… or swp1, swp2…, one prefix and numbers from 1.
        found = {index: re.fullmatch(r"(.*?)(\d+)", names[index]) for index in ethernet}
        prefixes = {match[1] for match in found.values() if match}
        numbers = {index: int(match[2]) for index, match in found.items() if match}
        regular = len(ethernet) > 2 and len(prefixes) == 1 and len(numbers) == len(ethernet) and min(numbers.values())
        ports = numbers if regular else {}
    if len(set(ports.values())) != len(ports):
        ports = {}
    return {index: f"Port {ports[index]}" if index in ports else name for index, name in names.items()}


def _oids(sensors: Iterable[dict[str, Any]], tables: bool) -> list[str]:
    """OIDs of the sensors that are columns of tables, or of the others."""
    return list(dict.fromkeys(sensor["oid"] for sensor in sensors if ("table" in sensor) is tables))


def _value(sensor: dict[str, Any], values: dict[str, Any], tables: dict[str, dict[str, Any]]) -> Any:
    """Value of a sensor of a profile, one for all the rows of a table."""
    if not (table := sensor.get("table")):
        value = values.get(sensor["oid"])
        return None if value is None or text(value) in sensor["ignore"] else value
    rows = [value for value in tables.get(sensor["oid"], {}).values() if text(value) not in sensor["ignore"]]
    if table == "first" or not rows:
        return rows[0] if rows else None
    numbers = [value for row in rows if (value := number(row)) is not None]
    if not numbers:
        return None
    if table == "max":
        return max(numbers)
    return sum(numbers) / (len(numbers) if table == "average" else 1)


# Read at each poll, all at once.
LIVE = (
    IF_NAME,
    IF_OPER_STATUS,
    IF_ADMIN_STATUS,
    IF_HIGH_SPEED,
    IF_HC_IN_OCTETS,
    IF_HC_OUT_OCTETS,
    IF_IN_ERRORS,
    IF_OUT_ERRORS,
    HR_PROCESSOR_LOAD,
)
# Without them, a poll says nothing.
NEEDED = (IF_NAME, IF_DESCR, IF_OPER_STATUS)


class DeviceReader:
    """The polls of a device. What is in the tables but hardly changes is kept between two polls."""

    def __init__(self, client: SnmpClient) -> None:
        """Initialize."""
        self._client = client
        # Sensors of the profiles that this device has, by key.
        self.sensors: dict[str, dict[str, Any]] = {}
        self._still: dict[str, dict[str, Any]] | None = None
        # Row of the memory in the table of the storages.
        self._ram: str | None = None
        # Tables the device has, those it does not have, and those to read in their place.
        self._present: set[str] = set()
        self._absent: set[str] = set()
        self._instead: set[str] = set()

    def forget(self) -> None:
        """Read everything again at the next poll."""
        self._still = None
        self._absent.clear()
        self._instead.clear()

    async def async_probe(self, candidates: dict[str, list[dict[str, Any]]]) -> None:
        """Keep, for each sensor, the first description that the device answers."""
        sensors = [sensor for descriptions in candidates.values() for sensor in descriptions]
        values = await self._client.get(_oids(sensors, tables=False))
        tables = await self._client.table(_oids(sensors, tables=True))
        for key, descriptions in candidates.items():
            for sensor in descriptions:
                if _value(sensor, values, tables) is not None:
                    self.sensors[key] = sensor
                    break

    async def _read(self, columns: Iterable[str]) -> dict[str, dict[str, Any]]:
        """Columns of tables, but for those the device does not have."""
        tables = await self._client.table([column for column in dict.fromkeys(columns) if column not in self._absent])
        for column in NEEDED:
            if column in columns and column not in tables and column not in self._absent:
                raise SnmpError(f"the table {column} cannot be read")
        # A device that starts up can show empty tables for a while: those already seen are asked again.
        self._present |= {column for column, rows in tables.items() if rows}
        self._absent |= tables.keys() - self._present
        return tables

    async def async_read(self) -> Reading:
        """One poll."""
        if self._still is None:
            still = await self._read([IF_TYPE, IF_ALIAS, BRIDGE_PORT_INDEX, HR_STORAGE_TYPE])
            storages = still.get(HR_STORAGE_TYPE, {})
            self._ram = next((row for row, kind in storages.items() if str(kind) == HR_STORAGE_RAM), None)
            self._still = still
        size_oid, used_oid = f"{HR_STORAGE_SIZE}.{self._ram}", f"{HR_STORAGE_USED}.{self._ram}"
        sensors = self.sensors.values()
        # The uptime and the counters right after one another: a restart between the two would be missed.
        memory = [size_oid, used_oid] if self._ram else []
        values = await self._client.get([*_oids(sensors, tables=False), *memory, SYS_UPTIME])
        ticks = number(values.get(SYS_UPTIME))
        reading = Reading(dt_util.utcnow(), time.monotonic(), None if ticks is None else ticks / 100)
        tables = await self._read([*LIVE, *self._instead, *_oids(sensors, tables=True)])
        reading.interfaces = await self._interfaces(tables)
        if reading.uptime is None and not reading.interfaces:
            raise SnmpError("the device lets nothing be read")
        for key, sensor in self.sensors.items():
            if (value := _value(sensor, values, tables)) is not None:
                reading.extra[key] = value
        processors = tables.get(HR_PROCESSOR_LOAD, {}).values()
        if loads := [load for value in processors if (load := number(value)) is not None]:
            reading.cpu = round(sum(loads) / len(loads), 1)
        size, used = number(values.get(size_oid)), number(values.get(used_oid))
        if size and used is not None:
            reading.memory = round(100 * used / size, 1)
        return reading

    async def _names(self, tables: dict[str, dict[str, Any]]) -> dict[str, str]:
        """Name of each interface, by index."""
        names = {index: text(value) for index, value in tables.get(IF_NAME, {}).items()}
        if not names or not all(names.values()):
            await self._complete(tables, IF_DESCR)
            described = {index: text(value) for index, value in tables.get(IF_DESCR, {}).items()}
            names = {index: names.get(index) or described.get(index) or index for index in described | names}
        # Several interfaces of the same name are told apart by their index.
        twins = Counter(names.values())
        return {index: name if twins[name] == 1 else f"{name} #{index}" for index, name in names.items()}

    async def _complete(self, tables: dict[str, dict[str, Any]], *columns: str) -> None:
        """Read columns in place of missing ones: now, and with the others from the next poll on."""
        if missing := [column for column in columns if column not in tables]:
            tables |= await self._read(missing)
            self._instead.update(columns)

    async def _interfaces(self, tables: dict[str, dict[str, Any]]) -> dict[str, Interface]:
        """Every interface, by name."""
        names = await self._names(tables)
        if not names.keys() <= tables.get(IF_HC_IN_OCTETS, {}).keys() & tables.get(IF_HC_OUT_OCTETS, {}).keys():
            await self._complete(tables, IF_IN_OCTETS, IF_OUT_OCTETS)
        if not names.keys() <= tables.get(IF_HIGH_SPEED, {}).keys():
            await self._complete(tables, IF_SPEED)
        assert self._still is not None

        def column(oid: str) -> dict[str, Any]:
            return tables.get(oid, {})

        types, aliases = self._still.get(IF_TYPE, {}), self._still.get(IF_ALIAS, {})
        bridge = {
            str(value): int(port) for port, value in self._still.get(BRIDGE_PORT_INDEX, {}).items() if port.isdigit()
        }
        ethernet = {index for index in names if number(types.get(index)) in ETHERNET_TYPES}
        labels = _labels(names, ethernet, bridge)
        interfaces = {}
        for index, name in names.items():
            wide = index in column(IF_HC_IN_OCTETS) and index in column(IF_HC_OUT_OCTETS)
            slow = number(column(IF_SPEED).get(index))
            interfaces[name] = Interface(
                key=name,
                index=index,
                label=labels[index],
                ethernet=index in ethernet,
                up=number(column(IF_OPER_STATUS).get(index)) == STATUS_UP,
                enabled=number(column(IF_ADMIN_STATUS).get(index, STATUS_UP)) == STATUS_UP,
                alias=text(aliases.get(index)),
                speed=number(column(IF_HIGH_SPEED).get(index)) or (slow // 1_000_000 if slow else None),
                received=number(column(IF_HC_IN_OCTETS if wide else IF_IN_OCTETS).get(index)),
                sent=number(column(IF_HC_OUT_OCTETS if wide else IF_OUT_OCTETS).get(index)),
                bits=64 if wide else 32,
                receive_errors=number(column(IF_IN_ERRORS).get(index)),
                send_errors=number(column(IF_OUT_ERRORS).get(index)),
            )
        return interfaces
