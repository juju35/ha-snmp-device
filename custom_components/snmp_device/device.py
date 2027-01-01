"""What a device says of itself, read from the standard MIBs."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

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
    classes = await client.walk(ENT_CLASS)
    chassis = next((index for index, value in classes.items() if number(value) == CHASSIS), None)
    if chassis is not None:
        columns = {"model": ENT_MODEL, "firmware": ENT_SOFTWARE, "serial": ENT_SERIAL}
        entity = await client.get([f"{oid}.{chassis}" for oid in columns.values()])
        for name, oid in columns.items():
            setattr(identity, name, text(entity.get(f"{oid}.{chassis}")) or None)
    if identity.mac is None:
        macs = [mac for value in (await client.walk(IF_MAC)).values() if (mac := mac_address(value))]
        identity.mac = min(macs, default=None)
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


def _scalars(sensors: Iterable[dict[str, Any]]) -> list[str]:
    """OIDs of the sensors that are not tables."""
    return list(dict.fromkeys(sensor["oid"] for sensor in sensors if "table" not in sensor))


class DeviceReader:
    """The polls of a device. What is in the tables but hardly changes is kept between two polls."""

    def __init__(self, client: SnmpClient) -> None:
        """Initialize."""
        self._client = client
        # Sensors of the profiles that this device has, by key.
        self.sensors: dict[str, dict[str, Any]] = {}
        self._bridge: dict[str, int] | None = None
        self._aliases: dict[str, Any] = {}
        self._types: dict[str, Any] = {}
        # Tables the device does not have, not asked again at each poll.
        self._absent: set[str] = set()

    def forget(self) -> None:
        """Read everything again at the next poll."""
        self._bridge = None
        self._absent.clear()

    async def async_probe(self, candidates: dict[str, list[dict[str, Any]]]) -> None:
        """Keep, for each sensor, the first description that the device answers."""
        values = await self._client.get(_scalars(sensor for sensors in candidates.values() for sensor in sensors))
        for key, sensors in candidates.items():
            for sensor in sensors:
                if await self._value(sensor, values) is not None:
                    self.sensors[key] = sensor
                    break

    async def _value(self, sensor: dict[str, Any], values: dict[str, Any]) -> Any:
        """Value of a sensor: in values, or worked out from its table."""
        if not (table := sensor.get("table")):
            value = values.get(sensor["oid"])
            return None if value is None or text(value) in sensor["ignore"] else value
        column = await self._client.walk(sensor["oid"])
        rows = [value for value in column.values() if text(value) not in sensor["ignore"]]
        if table == "first" or not rows:
            return rows[0] if rows else None
        numbers = [value for row in rows if (value := number(row)) is not None]
        if not numbers:
            return None
        if table == "max":
            return max(numbers)
        return sum(numbers) / (len(numbers) if table == "average" else 1)

    async def _column(self, oid: str) -> dict[str, Any]:
        if oid in self._absent:
            return {}
        values = await self._client.walk(oid)
        if not values:
            self._absent.add(oid)
        return values

    async def async_read(self) -> Reading:
        """One poll."""
        values = await self._client.get([SYS_UPTIME, *_scalars(self.sensors.values())])
        ticks = number(values.get(SYS_UPTIME))
        reading = Reading(uptime=None if ticks is None else ticks / 100)
        for key, sensor in self.sensors.items():
            if (value := await self._value(sensor, values)) is not None:
                reading.extra[key] = value
        reading.interfaces = await self._interfaces()
        if reading.uptime is None and not reading.interfaces:
            raise SnmpError("the device lets nothing be read")
        loads = [
            load for value in (await self._column(HR_PROCESSOR_LOAD)).values() if (load := number(value)) is not None
        ]
        if loads:
            reading.cpu = round(sum(loads) / len(loads), 1)
        reading.memory = await self._memory()
        return reading

    async def _memory(self) -> float | None:
        kinds = await self._column(HR_STORAGE_TYPE)
        row = next((index for index, kind in kinds.items() if str(kind) == HR_STORAGE_RAM), None)
        if row is None:
            return None
        size_oid, used_oid = f"{HR_STORAGE_SIZE}.{row}", f"{HR_STORAGE_USED}.{row}"
        values = await self._client.get([size_oid, used_oid])
        size, used = number(values.get(size_oid)), number(values.get(used_oid))
        return round(100 * used / size, 1) if size and used is not None else None

    async def _interfaces(self) -> dict[str, Interface]:
        """Every interface, by name."""
        names = {index: text(value) for index, value in (await self._column(IF_NAME)).items()}
        if not names or not all(names.values()):
            described = {index: text(value) for index, value in (await self._client.walk(IF_DESCR)).items()}
            names = {index: names.get(index) or described.get(index) or index for index in described | names}
        if self._bridge is None:
            self._types = await self._client.walk(IF_TYPE)
            self._aliases = await self._client.walk(IF_ALIAS)
            bridge = await self._client.walk(BRIDGE_PORT_INDEX)
            self._bridge = {str(value): int(port) for port, value in bridge.items() if port.isdigit()}
        # Several interfaces of the same name are told apart by their index.
        twins = Counter(names.values())
        names = {index: name if twins[name] == 1 else f"{name} #{index}" for index, name in names.items()}
        ethernet = {index for index in names if number(self._types.get(index)) in ETHERNET_TYPES}
        labels = _labels(names, ethernet, self._bridge)
        oper = await self._client.walk(IF_OPER_STATUS)
        admin = await self._column(IF_ADMIN_STATUS)
        high_speed, speed = await self._column(IF_HIGH_SPEED), await self._column(IF_SPEED)
        wide_in, wide_out = await self._column(IF_HC_IN_OCTETS), await self._column(IF_HC_OUT_OCTETS)
        narrow_in = narrow_out = {}
        if not names.keys() <= wide_in.keys() & wide_out.keys():
            narrow_in, narrow_out = await self._column(IF_IN_OCTETS), await self._column(IF_OUT_OCTETS)
        errors_in, errors_out = await self._column(IF_IN_ERRORS), await self._column(IF_OUT_ERRORS)
        interfaces = {}
        for index, name in names.items():
            wide = index in wide_in and index in wide_out
            fast = number(high_speed.get(index))
            slow = number(speed.get(index))
            interfaces[name] = Interface(
                key=name,
                index=index,
                label=labels[index],
                ethernet=index in ethernet,
                up=number(oper.get(index)) == STATUS_UP,
                enabled=number(admin.get(index, STATUS_UP)) == STATUS_UP,
                alias=text(self._aliases.get(index)),
                speed=fast or (slow // 1_000_000 if slow else None),
                received=number((wide_in if wide else narrow_in).get(index)),
                sent=number((wide_out if wide else narrow_out).get(index)),
                bits=64 if wide else 32,
                receive_errors=number(errors_in.get(index)),
                send_errors=number(errors_out.get(index)),
            )
        return interfaces
