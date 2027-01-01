"""SNMP requests: GET and table reads over v1, v2c and v3."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from ipaddress import ip_address
from typing import Any

from homeassistant.const import CONF_HOST, CONF_PORT, CONF_USERNAME, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.singleton import singleton
from pysnmp.error import PySnmpError
from pysnmp.hlapi.v3arch import asyncio as hlapi
from pysnmp.hlapi.v3arch.asyncio.cmdgen import LCD
from pysnmp.proto import errind
from pysnmp.proto.rfc1905 import EndOfMibView, NoSuchInstance, NoSuchObject
from pysnmp.smi import view

from .const import (
    BULK_VALUES,
    CONF_AUTH_KEY,
    CONF_AUTH_PROTOCOL,
    CONF_COMMUNITY,
    CONF_PRIV_KEY,
    CONF_PRIV_PROTOCOL,
    CONF_VERSION,
    DEFAULT_COMMUNITY,
    DEFAULT_PORT,
    DOMAIN,
    MAX_COLUMNS,
    MAX_OBJECTS,
    MAX_ROWS,
    PROTOCOL_NONE,
    REQUEST_RETRIES,
    REQUEST_TIMEOUT,
    VERSION_1,
    VERSION_3,
)

AUTH = {
    "md5": hlapi.usmHMACMD5AuthProtocol,
    "sha": hlapi.usmHMACSHAAuthProtocol,
    "sha224": hlapi.usmHMAC128SHA224AuthProtocol,
    "sha256": hlapi.usmHMAC192SHA256AuthProtocol,
    "sha384": hlapi.usmHMAC256SHA384AuthProtocol,
    "sha512": hlapi.usmHMAC384SHA512AuthProtocol,
}
PRIV = {
    "des": hlapi.usmDESPrivProtocol,
    "aes128": hlapi.usmAesCfb128Protocol,
    "aes192": hlapi.usmAesCfb192Protocol,
    "aes256": hlapi.usmAesCfb256Protocol,
}
MISSING = (NoSuchObject, NoSuchInstance, EndOfMibView)
AUTH_ERRORS = (
    errind.UnknownUserName,
    errind.UnknownSecurityName,
    errind.UnsupportedSecurityLevel,
    errind.AuthenticationFailure,
    errind.AuthenticationError,
    errind.WrongDigest,
    errind.DecryptionError,
)
# errorStatus of an answer: noSuchName (v1) says that one of the objects does not exist, tooBig that the answer does
# not fit in a packet.
TOO_BIG = 1
NO_SUCH_NAME = 2
# The user exists but may read nothing at this security level.
ACCESS_DENIED = 16


class SnmpError(Exception):
    """The device does not answer, or answers with an error."""


class SnmpAuthError(SnmpError):
    """The device refuses the credentials (SNMPv3 only: a wrong community gets no answer at all)."""


def _create_engine() -> hlapi.SnmpEngine:
    """Reads the MIB files: to run in a thread."""
    engine = hlapi.SnmpEngine()
    controller = view.MibViewController(engine.message_dispatcher.mib_instrum_controller.get_mib_builder())
    engine.cache["mibViewController"] = controller
    controller.mibBuilder.load_modules()
    return engine


@dataclass(slots=True)
class _Shared:
    engine: hlapi.SnmpEngine
    users: int = 0


@dataclass(slots=True)
class _Engines:
    """The SNMP engines in use.

    An engine knows one set of keys per user name: two devices with the same SNMPv3 user and other keys would take
    each other's. So one engine for each set of credentials, and one for all the communities.
    """

    shared: dict[tuple[Any, ...], _Shared] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def async_acquire(self, hass: HomeAssistant, key: tuple[Any, ...]) -> hlapi.SnmpEngine:
        async with self.lock:
            if key not in self.shared:
                self.shared[key] = _Shared(await hass.async_add_executor_job(_create_engine))
            self.shared[key].users += 1
            return self.shared[key].engine

    @callback
    def release(self, key: tuple[Any, ...]) -> None:
        shared = self.shared[key]
        shared.users -= 1
        if not shared.users:
            del self.shared[key]
            _close(shared.engine)


@callback
def _close(engine: hlapi.SnmpEngine) -> None:
    LCD.unconfigure(engine, None)
    engine.close_dispatcher()


@singleton(f"{DOMAIN}_engines")
@callback
def _engines(hass: HomeAssistant) -> _Engines:
    engines = _Engines()

    @callback
    def _stop(_: Event) -> None:
        for shared in engines.shared.values():
            LCD.unconfigure(shared.engine, None)

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop)
    return engines


def _credentials(data: Mapping[str, Any]) -> hlapi.CommunityData | hlapi.UsmUserData:
    version = data[CONF_VERSION]
    if version != VERSION_3:
        return hlapi.CommunityData(
            data.get(CONF_COMMUNITY, DEFAULT_COMMUNITY), mpModel=0 if version == VERSION_1 else 1
        )
    auth = data.get(CONF_AUTH_PROTOCOL, PROTOCOL_NONE)
    priv = data.get(CONF_PRIV_PROTOCOL, PROTOCOL_NONE)
    keys: dict[str, Any] = {}
    if auth != PROTOCOL_NONE:
        keys |= {"authKey": data.get(CONF_AUTH_KEY), "authProtocol": AUTH[auth]}
    if priv != PROTOCOL_NONE:
        keys |= {"privKey": data.get(CONF_PRIV_KEY), "privProtocol": PRIV[priv]}
    return hlapi.UsmUserData(data[CONF_USERNAME], **keys)


def _engine_key(data: Mapping[str, Any]) -> tuple[Any, ...]:
    """Devices with the same key share their engine."""
    if data[CONF_VERSION] != VERSION_3:
        return ()
    names = (CONF_USERNAME, CONF_AUTH_PROTOCOL, CONF_AUTH_KEY, CONF_PRIV_PROTOCOL, CONF_PRIV_KEY)
    return tuple(data.get(name) for name in names)


def _is_address(host: str) -> bool:
    try:
        ip_address(host)
    except ValueError:
        return False
    return True


class SnmpClient:
    """The requests to one device, one at a time: the processor of a switch is small."""

    def __init__(self, engine: hlapi.SnmpEngine, auth: Any, address: tuple[str, int], v1: bool) -> None:
        """Use async_create."""
        self._engine = engine
        self._auth = auth
        self._address = address
        self._target: Any = None
        self._v1 = v1
        self._release: Callable[[], None] | None = None

    @classmethod
    async def async_create(cls, hass: HomeAssistant, data: Mapping[str, Any]) -> SnmpClient:
        """Client for the address and credentials of a config entry. To close after use."""
        engines, key = _engines(hass), _engine_key(data)
        engine = await engines.async_acquire(hass, key)
        address = (data[CONF_HOST], int(data.get(CONF_PORT, DEFAULT_PORT)))
        try:
            client = cls(engine, _credentials(data), address, data[CONF_VERSION] == VERSION_1)
            await client.async_resolve()
        except (PySnmpError, SnmpError) as err:
            engines.release(key)
            raise SnmpError(str(err)) from err
        client._release = partial(engines.release, key)
        return client

    @callback
    def close(self) -> None:
        """Give the engine back."""
        if self._release:
            self._release()
            self._release = None

    async def async_resolve(self) -> None:
        """Look the host name up, the first time and after a silence: its address may have changed."""
        if self._target is not None and _is_address(self._address[0]):
            return
        transport = hlapi.Udp6TransportTarget if ":" in self._address[0] else hlapi.UdpTransportTarget
        try:
            self._target = await transport.create(self._address, timeout=REQUEST_TIMEOUT, retries=REQUEST_RETRIES)
        except (PySnmpError, OSError) as err:
            raise SnmpError(str(err)) from err

    async def _request(self, command: Any, oids: list[str], *args: int) -> tuple[int, int, list[tuple[str, Any]]]:
        objects = [hlapi.ObjectType(hlapi.ObjectIdentity(oid)) for oid in oids]
        try:
            indication, status, index, rows = await command(
                self._engine, self._auth, self._target, hlapi.ContextData(), *args, *objects, lookupMib=False
            )
        except (PySnmpError, OSError) as err:
            raise SnmpError(str(err)) from err
        if indication:
            if isinstance(indication, AUTH_ERRORS):
                raise SnmpAuthError(str(indication))
            raise SnmpError(str(indication))
        if int(status) == ACCESS_DENIED:
            raise SnmpAuthError("access denied")
        return int(status), int(index or 0), [(str(row[0]), row[1]) for row in rows]

    async def get(self, oids: list[str]) -> dict[str, Any]:
        """Values of these objects, without those that the device does not have or fails to give."""
        values: dict[str, Any] = {}
        pending = [oids[start : start + MAX_OBJECTS] for start in range(0, len(oids), MAX_OBJECTS)]
        while pending:
            chunk = pending.pop()
            status, index, rows = await self._request(hlapi.get_cmd, chunk)
            if not status:
                values |= {oid: value for oid, value in rows if not isinstance(value, MISSING)}
            elif status != TOO_BIG and 1 <= index <= len(chunk):
                # One object fails the whole request (an unknown one does in SNMPv1): ask again without it.
                if rest := chunk[: index - 1] + chunk[index:]:
                    pending.append(rest)
            elif len(chunk) > 1:
                middle = len(chunk) // 2
                pending += [chunk[:middle], chunk[middle:]]
        return values

    async def table(self, columns: list[str]) -> dict[str, dict[str, Any]]:
        """Columns of tables, read side by side: by column, the index of each row and its value.

        A column that the device does not have is empty. One that it fails to give is left out: what was read of it
        must not pass for the whole.
        """
        tables: dict[str, dict[str, Any]] = {}
        pending = [columns[start : start + MAX_COLUMNS] for start in range(0, len(columns), MAX_COLUMNS)]
        for group in pending:
            tables |= await self._group(group)
        return tables

    async def _group(self, columns: list[str]) -> dict[str, dict[str, Any]]:
        tables: dict[str, dict[str, Any]] = {column: {} for column in columns}
        # Columns still to read, and the last object seen in each.
        cursor = {column: column for column in columns}
        values = BULK_VALUES
        while cursor:
            asked = list(cursor)[:values]
            oids = [cursor[column] for column in asked]
            if self._v1:
                status, index, rows = await self._request(hlapi.next_cmd, oids)
            else:
                status, index, rows = await self._request(hlapi.bulk_cmd, oids, 0, values // len(asked))
            if status == TOO_BIG and values > 1:
                values //= 2
                continue
            if status:
                # In SNMPv1, there is nothing after this column. Otherwise it cannot be read.
                failed = asked[index - 1] if 1 <= index <= len(asked) else asked[0]
                del cursor[failed]
                if not (self._v1 and status == NO_SUCH_NAME):
                    del tables[failed]
                continue
            ended = set() if rows else set(asked)
            for position, (oid, value) in enumerate(rows):
                column = asked[position % len(asked)]
                if column in ended:
                    continue
                row = oid[len(column) + 1 :] if oid.startswith(f"{column}.") else None
                # Past the column, or an agent that goes round in circles.
                if (
                    row is None
                    or row in tables[column]
                    or isinstance(value, MISSING)
                    or len(tables[column]) >= MAX_ROWS
                ):
                    ended.add(column)
                    continue
                tables[column][row] = value
                cursor[column] = oid
            for column in ended:
                del cursor[column]
        return tables
