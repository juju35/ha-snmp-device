"""Traffic totals that only go up, whatever the counters of the device do.

A counter of the device goes back to zero when it restarts, and a 32-bit one every 4.29 GB. Home Assistant takes
both for a reset and loses what went through between the last reading and the wrap.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from datetime import datetime
from typing import Any

TICKS_WRAP = 2**32 / 100  # seconds: sysUpTime goes back to zero after 497 days
# The uptime may lag behind the clock by this much, in seconds or as a share of the time gone by, without a restart.
UPTIME_MARGIN = 120
UPTIME_DRIFT = 0.01
# Above the link's speed by this much, what looks like a wrap is a counter cleared by hand.
SPEED_MARGIN = 1.1


def has_restarted(previous: float | None, current: float | None, elapsed: float) -> bool:
    """Whether the device restarted between two readings of its uptime, elapsed seconds apart.

    After a long gap, the uptime can be longer than the last one known in spite of a restart: it is then shorter
    than the time gone by.
    """
    if previous is None or current is None:
        return False
    margin = max(UPTIME_MARGIN, elapsed * UPTIME_DRIFT)
    late = previous + elapsed - current
    if current >= previous:
        return late > margin
    return abs(late - TICKS_WRAP) > margin


def counted(previous: int, current: int, bits: int, elapsed: float, speed: int | None, restarted: bool) -> int:
    """Bytes gone through between two readings of a counter."""
    if restarted:
        return current
    if current >= previous:
        return current - previous
    wrapped = current + 2**bits - previous
    # Only a 32-bit counter wraps in a lifetime. Without a known speed, 10 Gbit/s.
    possible = (speed or 10_000) * 125_000 * elapsed * SPEED_MARGIN
    return wrapped if bits == 32 and wrapped <= possible else current


@dataclass(frozen=True, slots=True)
class Moment:
    """When a reading was made."""

    at: datetime
    local: datetime
    clock: float
    uptime: float | None


@dataclass(slots=True)
class Traffic:
    """One direction of one interface. Saved, so that a restart of Home Assistant loses nothing."""

    total: int = 0
    raw: int | None = None
    bits: int = 32
    day: str = ""
    today: int = 0
    month: str = ""
    this_month: int = 0
    # Uptime of the device and time of the last reading: an interface can be missing from some readings.
    uptime: float | None = None
    at: str | None = None
    # Taking over a YAML sensor: its last value, and the total at that time.
    legacy: int | None = None
    legacy_total: int = 0
    # Not saved.
    rate: float | None = None
    clock: float | None = None

    def update(self, raw: int, bits: int, speed: int | None, moment: Moment, longest: float) -> None:
        """Count one reading. longest: seconds past which a rate would only be an average over a gap."""
        added, elapsed, restarted = 0, 0.0, False
        if self.raw is None:
            self.total = self.total or raw
        else:
            elapsed = self._elapsed(moment)
            restarted = has_restarted(self.uptime, moment.uptime, elapsed)
            # Between a 32-bit counter and a 64-bit one, nothing can be compared.
            if restarted or bits == self.bits:
                added = counted(self.raw, raw, bits, elapsed, speed, restarted)
        self.raw, self.bits = raw, bits
        self.uptime, self.at, self.clock = moment.uptime, moment.at.isoformat(), moment.clock
        self.total += added
        self.rate = added / elapsed if 0 < elapsed <= longest and not restarted else None
        local = moment.local
        day, month = local.strftime("%Y-%m-%d"), local.strftime("%Y-%m")
        self.today = added + (self.today if day == self.day else 0)
        self.this_month = added + (self.this_month if month == self.month else 0)
        self.day, self.month = day, month

    def _elapsed(self, moment: Moment) -> float:
        """Seconds since the last reading: by the clock that never jumps, or by the date after a restart."""
        if self.clock is not None:
            return max(0.0, moment.clock - self.clock)
        return max(0.0, (moment.at - datetime.fromisoformat(self.at)).total_seconds()) if self.at else 0.0

    def follow(self, legacy: int) -> None:
        """Remember the value of the YAML sensor that this total will replace."""
        self.legacy, self.legacy_total = legacy, self.total

    def take_over(self) -> None:
        """Go on from the last value of the YAML sensor."""
        if self.legacy is not None:
            self.total = self.legacy + self.total - self.legacy_total
            self.legacy = None

    def as_dict(self) -> dict[str, Any]:
        """What is saved."""
        data = asdict(self)
        del data["rate"], data["clock"]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Traffic:
        """Read what was saved, by this version or another one."""
        known = {item.name for item in fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in known})
