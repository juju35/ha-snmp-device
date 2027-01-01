"""The totals: wraps, restarts, counters cleared, days and months."""

from __future__ import annotations

from datetime import datetime

import pytest

from custom_components.snmp_device.traffic import TICKS_WRAP, Traffic, counted, has_restarted

NOW = datetime(2027, 1, 31, 23, 59)
MAX32 = 2**32


@pytest.mark.parametrize(
    ("previous", "current", "elapsed", "restarted"),
    [
        (1000, 1030, 30, False),
        (1000, 10, 30, True),
        (TICKS_WRAP - 10, 20, 30, False),  # the uptime itself wraps, after 497 days
        (TICKS_WRAP - 10, 5000, 30, True),
        (None, 10, 30, False),
        (1000, None, 30, False),
    ],
)
def test_restart(previous: float | None, current: float | None, elapsed: float, restarted: bool) -> None:
    """A restart is a shorter uptime, but for its own wrap."""
    assert has_restarted(previous, current, elapsed) is restarted


@pytest.mark.parametrize(
    ("previous", "current", "bits", "speed", "restarted", "expected"),
    [
        (100, 250, 32, 1000, False, 150),
        (MAX32 - 100, 50, 32, 1000, False, 150),  # wrapped
        (MAX32 - 100, 50, 32, 1000, True, 50),  # restarted
        (1000, 50, 32, 100, False, 50),  # cleared by hand: 4.29 GB in 30 s is too much for 100 Mbit/s
        (10**12, 50, 64, 1000, False, 50),
        (MAX32 - 100, 50, 32, None, False, 150),
    ],
)
def test_counted(previous: int, current: int, bits: int, speed: int | None, restarted: bool, expected: int) -> None:
    """Bytes between two readings 30 s apart."""
    assert counted(previous, current, bits, 30, speed, restarted) == expected


def test_total_only_goes_up() -> None:
    """Through a wrap and a restart."""
    traffic = Traffic()
    traffic.update(MAX32 - 1000, 32, None, 1000, False, NOW)
    assert (traffic.total, traffic.rate, traffic.today) == (MAX32 - 1000, None, 0)
    traffic.update(2000, 32, 30, 1000, False, NOW)
    assert traffic.total == MAX32 + 2000
    assert traffic.rate == 100
    traffic.update(500, 32, 30, 1000, True, NOW)
    assert traffic.total == MAX32 + 2500


def test_change_of_counter_size() -> None:
    """From v1 to v2c: the 64-bit counter is far above, nothing is counted for the change."""
    traffic = Traffic()
    traffic.update(1000, 32, None, 1000, False, NOW)
    traffic.update(10**12, 64, 30, 1000, False, NOW)
    assert traffic.total == 1000
    traffic.update(10**12 + 5, 64, 30, 1000, False, NOW)
    assert traffic.total == 1005


def test_periods() -> None:
    """Today and this month start again at zero."""
    traffic = Traffic()
    traffic.update(0, 64, None, 1000, False, NOW)
    traffic.update(10, 64, 30, 1000, False, NOW)
    assert (traffic.today, traffic.this_month) == (10, 10)
    traffic.update(15, 64, 30, 1000, False, datetime(2027, 2, 1))
    assert (traffic.today, traffic.this_month, traffic.total) == (5, 5, 15)


def test_saved_and_read_back() -> None:
    """Unknown keys of another version are ignored."""
    traffic = Traffic(total=5, raw=3, today=1, day="2027-01-31")
    assert Traffic.from_dict(traffic.as_dict() | {"later": 1}) == traffic
