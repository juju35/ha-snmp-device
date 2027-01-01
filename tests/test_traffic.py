"""The totals: wraps, restarts, counters cleared, days and months."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from custom_components.snmp_device.traffic import TICKS_WRAP, Moment, Traffic, counted, has_restarted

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
        (3600, 4 * 3600, 5 * 3600, True),  # restarted during a long gap, 4 h ago
        (3600, 6 * 3600 - 60, 5 * 3600, False),
        (10**6, 10**6 + 99_500, 100_000, False),  # its clock runs a little slow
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


class Counter:
    """A counter read every 30 s."""

    def __init__(self, bits: int = 32, start: datetime = NOW) -> None:
        self.traffic = Traffic()
        self.bits = bits
        self.start = start
        self.seconds = 0.0
        self.boot = -1_000_000.0

    def read(self, raw: int, after: float = 30) -> Traffic:
        self.seconds += after
        at = self.start + timedelta(seconds=self.seconds)
        moment = Moment(at, at, self.seconds, self.seconds - self.boot)
        self.traffic.update(raw, self.bits, 1000, moment, 90)
        return self.traffic

    def restart(self) -> None:
        self.boot = self.seconds


def test_total_only_goes_up() -> None:
    """Through a wrap and a restart."""
    counter = Counter()
    traffic = counter.read(MAX32 - 1000)
    assert (traffic.total, traffic.rate, traffic.today) == (MAX32 - 1000, None, 0)
    counter.read(2000)
    assert traffic.total == MAX32 + 2000
    assert traffic.rate == 100
    counter.restart()
    counter.read(500)
    assert traffic.total == MAX32 + 2500
    assert traffic.rate is None


def test_restart_seen_by_a_port_read_later() -> None:
    """A port missing from the first readings after a restart: not a wrap, which would add gigabytes."""
    counter = Counter()
    traffic = counter.read(3_000_000_000)
    counter.restart()
    # The reading at 30 s does not have the port.
    counter.read(1000, after=60)
    assert traffic.total == 3_000_001_000


def test_change_of_counter_size() -> None:
    """From v1 to v2c: the 64-bit counter is far above, nothing is counted for the change."""
    counter = Counter()
    traffic = counter.read(1000)
    counter.bits = 64
    counter.read(10**12)
    assert traffic.total == 1000
    counter.read(10**12 + 5)
    assert traffic.total == 1005


def test_gap() -> None:
    """Counted, without a rate."""
    counter = Counter(64)
    traffic = counter.read(1000)
    counter.read(5000, after=300)
    assert (traffic.total, traffic.rate) == (5000, None)


def test_periods() -> None:
    """Today and this month start again at zero."""
    counter = Counter(64, NOW - timedelta(seconds=40))
    traffic = counter.read(0)
    counter.read(10)
    assert (traffic.today, traffic.this_month) == (10, 10)
    counter.read(15, after=60)
    assert (traffic.today, traffic.this_month, traffic.total) == (5, 5, 15)


def test_saved_and_read_back() -> None:
    """Unknown keys of another version are ignored, the date takes over from the clock."""
    counter = Counter(64)
    counter.read(1000)
    counter.read(1030)
    saved = counter.traffic.as_dict()
    counter.traffic = Traffic.from_dict(saved | {"later": 1})
    assert counter.traffic.clock is None
    assert counter.read(1060).rate == 1
