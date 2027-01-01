"""The requests: errors of the agent, v1, large answers, tables without an end."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pysnmp.proto import errind
from pysnmp.proto.rfc1902 import Integer
from pysnmp.proto.rfc1905 import endOfMibView, noSuchObject

from custom_components.snmp_device.client import SnmpAuthError, SnmpClient, SnmpError
from custom_components.snmp_device.const import MAX_ROWS

MODULE = "custom_components.snmp_device.client.hlapi"


def _client(v1: bool = False) -> SnmpClient:
    return SnmpClient(None, None, ("192.168.1.20", 161), v1)


def _asked(objects: tuple[Any, ...]) -> list[str]:
    return [str(item._ObjectType__args[0]._ObjectIdentity__args[0]) for item in objects]


def _command(answer: Any) -> Any:
    async def command(_engine: Any, _auth: Any, _target: Any, _context: Any, *args: Any, **_: Any) -> Any:
        return answer(_asked(tuple(arg for arg in args if not isinstance(arg, int))), args)

    return command


async def test_get_leaves_out_what_is_missing() -> None:
    """A missing object is not a value."""

    def answer(oids: list[str], _: Any) -> Any:
        return None, 0, 0, [(oids[0], Integer(5)), (oids[1], noSuchObject)]

    with patch(f"{MODULE}.get_cmd", _command(answer)):
        assert await _client().get(["1.1", "1.2"]) == {"1.1": 5}


async def test_get_v1_asks_again_without_the_unknown_object() -> None:
    """SNMPv1 refuses the whole request for one unknown object."""

    def answer(oids: list[str], _: Any) -> Any:
        if "1.2" in oids:
            return None, 2, oids.index("1.2") + 1, [(oid, Integer(0)) for oid in oids]
        return None, 0, 0, [(oid, Integer(1)) for oid in oids]

    with patch(f"{MODULE}.get_cmd", _command(answer)):
        assert await _client(True).get(["1.1", "1.2", "1.3"]) == {"1.1": 1, "1.3": 1}


async def test_get_splits_what_is_too_big() -> None:
    """An answer that does not fit in a packet is asked in two parts."""

    def answer(oids: list[str], _: Any) -> Any:
        return (None, 1, 0, []) if len(oids) > 2 else (None, 0, 0, [(oid, Integer(1)) for oid in oids])

    with patch(f"{MODULE}.get_cmd", _command(answer)):
        assert len(await _client().get([f"1.{n}" for n in range(1, 8)])) == 7


@pytest.mark.parametrize(
    ("indication", "status", "error"),
    [
        (errind.requestTimedOut, 0, SnmpError),
        (errind.wrongDigest, 0, SnmpAuthError),
        (errind.unknownUserName, 0, SnmpAuthError),
        (None, 16, SnmpAuthError),
    ],
)
async def test_errors(indication: Any, status: int, error: type[Exception]) -> None:
    """No answer, and refused credentials."""
    with (
        patch(f"{MODULE}.get_cmd", _command(lambda *_: (indication, status, 0, []))),
        pytest.raises(SnmpError) as raised,
    ):
        await _client().get(["1.1"])
    assert type(raised.value) is error


async def test_get_keeps_the_others_when_one_fails() -> None:
    """A genErr on one object does not lose the uptime asked with it."""

    def answer(oids: list[str], _: Any) -> Any:
        if "1.2" in oids:
            return None, 5, oids.index("1.2") + 1, []
        return None, 0, 0, [(oid, Integer(1)) for oid in oids]

    with patch(f"{MODULE}.get_cmd", _command(answer)):
        assert await _client().get(["1.1", "1.2", "1.3"]) == {"1.1": 1, "1.3": 1}

    def without_index(oids: list[str], _: Any) -> Any:
        return (None, 5, 0, []) if "1.2" in oids else (None, 0, 0, [(oid, Integer(1)) for oid in oids])

    with patch(f"{MODULE}.get_cmd", _command(without_index)):
        assert await _client().get(["1.1", "1.2", "1.3"]) == {"1.1": 1, "1.3": 1}


class Agent:
    """Tables given by GetNext and GetBulk, as a real agent does."""

    def __init__(self, tables: dict[str, int], largest: int = 1000) -> None:
        rows = [(*map(int, base.split(".")), row) for base, count in tables.items() for row in range(1, count + 1)]
        self.oids = sorted(rows)
        self.largest = largest
        self.broken = ""
        self.requests = 0

    def _next(self, oid: str) -> tuple[str, Any] | None:
        asked = tuple(map(int, oid.split(".")))
        found = next((item for item in self.oids if item > asked), None)
        return (".".join(map(str, found)), Integer(found[-1])) if found else None

    def answer(self, oids: list[str], args: Any) -> Any:
        self.requests += 1
        for index, oid in enumerate(oids, 1):
            if self.broken and oid.startswith(self.broken):
                return None, 5, index, []
        if args and args[0] == 0:
            if len(oids) * args[1] > self.largest:
                return None, 1, 0, []
            rows = []
            for _ in range(args[1]):
                following = [self._next(oid) or (oid, endOfMibView) for oid in oids]
                rows += following
                oids = [oid for oid, _ in following]
            return None, 0, 0, rows
        following = [self._next(oid) for oid in oids]
        if None in following:
            return None, 2, following.index(None) + 1, []
        return None, 0, 0, following

    def serve(self) -> Any:
        command = _command(self.answer)
        return patch.multiple(MODULE, bulk_cmd=command, next_cmd=command)


@pytest.mark.parametrize("v1", [False, True])
async def test_table_reads_columns_side_by_side(v1: bool) -> None:
    """Columns of other lengths, a missing one, 1.20 which is not in 1.2, and the last of the device."""
    agent = Agent({"1.2": 30, "1.4": 7, "1.20": 3, "1.21": 30})
    with agent.serve():
        tables = await _client(v1).table(["1.2", "1.3", "1.4", "1.21"])
    assert {column: len(rows) for column, rows in tables.items()} == {"1.2": 30, "1.3": 0, "1.4": 7, "1.21": 30}
    assert tables["1.4"]["7"] == 7
    assert agent.requests <= (33 if v1 else 6)


async def test_table_with_many_columns_and_small_packets() -> None:
    """More columns than a request takes, and a device with a small memory."""
    agent = Agent({f"1.{column}": 5 for column in range(1, 24)}, largest=6)
    with agent.serve():
        tables = await _client().table([f"1.{column}" for column in range(1, 24)])
    assert all(len(rows) == 5 for rows in tables.values())
    assert len(tables) == 23


@pytest.mark.parametrize("v1", [False, True])
async def test_table_leaves_out_what_fails(v1: bool) -> None:
    """A column cut short by an error does not pass for a whole one; the others are read."""
    agent = Agent({"1.2": 30, "1.3": 30})
    agent.broken = "1.3."
    with agent.serve():
        tables = await _client(v1).table(["1.2", "1.3"])
    assert list(tables) == ["1.2"]
    assert len(tables["1.2"]) == 30


async def test_table_never_ends() -> None:
    """An agent that goes round in circles, or whose table has no end, is given up."""
    with patch(f"{MODULE}.bulk_cmd", _command(lambda *_: (None, 0, 0, [("1.2.1", Integer(1))]))):
        assert await _client().table(["1.2"]) == {"1.2": {"1": 1}}
    with Agent({"1.2": MAX_ROWS + 50}).serve():
        assert len((await _client().table(["1.2"]))["1.2"]) == MAX_ROWS


async def test_engines(hass: HomeAssistant) -> None:
    """One for the communities, one for each set of v3 keys, closed with their last device."""
    community = {"host": "192.168.1.20", "version": "2c", "community": "a"}
    user = {"host": "192.168.1.20", "version": "3", "username": "ha", "auth_protocol": "sha", "auth_key": "12345678"}
    with patch("custom_components.snmp_device.client._create_engine", MagicMock):
        clients = [
            await SnmpClient.async_create(hass, data)
            for data in (community, community | {"community": "b"}, user, user, user | {"auth_key": "87654321"})
        ]
        first, second, third, fourth, other = (client._engine for client in clients)
        assert first is second
        assert third is fourth
        assert len({id(engine) for engine in (first, third, other)}) == 3
        clients[2].close()
        clients[2].close()
        third.close_dispatcher.assert_not_called()
        clients[3].close()
        third.close_dispatcher.assert_called_once()
        for client in clients:
            client.close()


async def test_host_name_looked_up_again() -> None:
    """A name may have a new address, an address does not."""
    with patch(f"{MODULE}.UdpTransportTarget.create", AsyncMock()) as create:
        for host, lookups in (("switch.local", 2), ("192.168.1.20", 1)):
            create.reset_mock()
            client = SnmpClient(None, None, (host, 161), False)
            await client.async_resolve()
            await client.async_resolve()
            assert create.await_count == lookups
