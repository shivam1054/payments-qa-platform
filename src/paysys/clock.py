"""Time and ids are injected so tests and the simulation are deterministic and replayable."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta


class Clock:
    """A controllable clock. `advance()` moves time; nothing reads the wall clock."""

    def __init__(self, start: datetime | None = None):
        self._now = start or datetime(2027, 1, 4, 9, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def iso(self) -> str:
        return self._now.isoformat().replace("+00:00", "Z")

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)


class Ids:
    """Readable, unique, seed-reproducible ids: acct_0001f3a2c9..."""

    def __init__(self, seed: int = 0):
        self._rng = random.Random(seed)
        self._n = 0

    def new(self, prefix: str) -> str:
        self._n += 1
        return f"{prefix}_{self._n:06d}{self._rng.getrandbits(40):010x}"
