"""The requests: errors of the agent, v1, large answers, tables without an end."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from pysnmp.proto import errind
from pysnmp.proto.rfc1902 import Integer
from pysnmp.proto.rfc1905 import endOfMibView, noSuchObject

from custom_components.snmp_device.client import SnmpAuthError, SnmpClient, SnmpError
from custom_components.snmp_device.const import MAX_ROWS

MODULE = "custom_components.snmp_device.client.hlapi"


def _client(v1: bool = False) -> SnmpClient:
    return SnmpClient(None, None, None, v1)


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


async def test_walk_stops_at_the_end_of_the_column() -> None:
    """Rows of the next column are not taken, 1.20 is not in 1.2."""
    rows = [("1.2.1", Integer(1)), ("1.2.2", Integer(2)), ("1.20.1", Integer(9))]
    with patch(f"{MODULE}.bulk_cmd", _command(lambda *_: (None, 0, 0, rows))):
        assert await _client().walk("1.2") == {"1": 1, "2": 2}
    with patch(f"{MODULE}.bulk_cmd", _command(lambda *_: (None, 0, 0, [("1.2.1", endOfMibView)]))):
        assert await _client().walk("1.2") == {}


async def test_walk_never_ends() -> None:
    """An agent that goes round in circles, or whose table has no end, is given up."""
    same = [("1.2.1", Integer(1))]
    with patch(f"{MODULE}.bulk_cmd", _command(lambda *_: (None, 0, 0, same))):
        assert await _client().walk("1.2") == {"1": 1}

    def endless(oids: list[str], _: Any) -> Any:
        last = int(oids[0].rpartition(".")[2]) if oids[0] != "1.2" else 0
        return None, 0, 0, [(f"1.2.{last + n}", Integer(1)) for n in range(1, 21)]

    with patch(f"{MODULE}.bulk_cmd", _command(endless)):
        assert len(await _client().walk("1.2")) == MAX_ROWS


async def test_walk_v1_row_by_row() -> None:
    """SNMPv1 has no GetBulk."""

    def answer(oids: list[str], _: Any) -> Any:
        following = {"1.2": "1.2.1", "1.2.1": "1.2.2", "1.2.2": "1.3.1"}[oids[0]]
        return None, 0, 0, [(following, Integer(1))]

    with patch(f"{MODULE}.next_cmd", _command(answer)):
        assert list(await _client(True).walk("1.2")) == ["1", "2"]
