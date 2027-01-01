"""SNMP requests: GET and table reads over v1, v2c and v3."""

from __future__ import annotations

from collections.abc import Mapping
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
    BULK_ROWS,
    CONF_AUTH_KEY,
    CONF_AUTH_PROTOCOL,
    CONF_COMMUNITY,
    CONF_PRIV_KEY,
    CONF_PRIV_PROTOCOL,
    CONF_VERSION,
    DEFAULT_COMMUNITY,
    DEFAULT_PORT,
    DOMAIN,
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


@singleton(f"{DOMAIN}_engine")
async def async_get_engine(hass: HomeAssistant) -> hlapi.SnmpEngine:
    """The SNMP engine, shared by every device. Its MIB files are read in a thread, not in the event loop."""

    def _create() -> hlapi.SnmpEngine:
        engine = hlapi.SnmpEngine()
        controller = view.MibViewController(engine.message_dispatcher.mib_instrum_controller.get_mib_builder())
        engine.cache["mibViewController"] = controller
        controller.mibBuilder.load_modules()
        return engine

    engine = await hass.async_add_executor_job(_create)

    @callback
    def _stop(_: Event) -> None:
        LCD.unconfigure(engine, None)

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop)
    return engine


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


def _suffix(oid: str, base: str) -> str | None:
    """What follows base in oid, None when oid is outside of it."""
    return oid[len(base) + 1 :] if oid.startswith(f"{base}.") else None


class SnmpClient:
    """The requests to one device, one at a time: the processor of a switch is small."""

    def __init__(self, engine: hlapi.SnmpEngine, auth: Any, target: Any, v1: bool) -> None:
        """Use async_create."""
        self._engine = engine
        self._auth = auth
        self._target = target
        self._v1 = v1

    @classmethod
    async def async_create(cls, hass: HomeAssistant, data: Mapping[str, Any]) -> SnmpClient:
        """Client for the address and credentials of a config entry."""
        engine = await async_get_engine(hass)
        address = (data[CONF_HOST], int(data.get(CONF_PORT, DEFAULT_PORT)))
        transport = hlapi.Udp6TransportTarget if ":" in data[CONF_HOST] else hlapi.UdpTransportTarget
        try:
            target = await transport.create(address, timeout=REQUEST_TIMEOUT, retries=REQUEST_RETRIES)
            auth = _credentials(data)
        except (PySnmpError, OSError) as err:
            raise SnmpError(str(err)) from err
        return cls(engine, auth, target, data[CONF_VERSION] == VERSION_1)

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
        """Values of these objects, without those that the device does not have."""
        values: dict[str, Any] = {}
        pending = [oids[start : start + BULK_ROWS] for start in range(0, len(oids), BULK_ROWS)]
        while pending:
            chunk = pending.pop()
            status, index, rows = await self._request(hlapi.get_cmd, chunk)
            if status == TOO_BIG and len(chunk) > 1:
                middle = len(chunk) // 2
                pending += [chunk[:middle], chunk[middle:]]
            elif status == NO_SUCH_NAME and 1 <= index <= len(chunk):
                # SNMPv1 refuses the whole request for one unknown object: ask again without it.
                if rest := chunk[: index - 1] + chunk[index:]:
                    pending.append(rest)
            elif not status:
                values |= {oid: value for oid, value in rows if not isinstance(value, MISSING)}
        return values

    async def walk(self, base: str) -> dict[str, Any]:
        """One column of a table: what follows its OID (the index of the row) and the value."""
        values: dict[str, Any] = {}
        oid = base
        count = BULK_ROWS
        while len(values) < MAX_ROWS:
            if self._v1:
                status, _, rows = await self._request(hlapi.next_cmd, [oid])
            else:
                status, _, rows = await self._request(hlapi.bulk_cmd, [oid], 0, count)
            if status == TOO_BIG and count > 1:
                count //= 2
                continue
            if status or not rows:
                break
            for name, value in rows:
                suffix = _suffix(name, base)
                # Past the column, or an agent that goes round in circles.
                if suffix is None or suffix in values or isinstance(value, MISSING):
                    return values
                values[suffix] = value
                oid = name
        return values
