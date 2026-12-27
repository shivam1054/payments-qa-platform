"""Outbox relay: publishes committed outbox rows to the broker, then marks them published.

A crash between publishing and marking means the row is published again next time: delivery
is at-least-once by design, and consumers deduplicate (FM-05, FM-06).
"""

from __future__ import annotations

import random

from paysys.broker import Broker
from paysys.clock import Clock
from paysys.store import Store


class OutboxRelay:
    def __init__(self, store: Store, broker: Broker, clock: Clock,
                 rng: random.Random | None = None, crash_before_mark: float = 0.0):  # fmt: skip
        self.store, self.broker, self.clock = store, broker, clock
        self.rng = rng or random.Random(0)
        self.crash_before_mark = crash_before_mark

    def run_once(self, batch: int = 50) -> int:
        rows = (
            self.store.read()
            .execute(
                "SELECT seq, topic, payload FROM outbox WHERE published_at IS NULL ORDER BY seq LIMIT ?",
                (batch,),
            )
            .fetchall()
        )
        for r in rows:
            self.broker.publish(r["topic"], r["payload"])
            if self.crash_before_mark and self.rng.random() < self.crash_before_mark:
                return 0  # simulated crash: published but not marked -> republished later
            with self.store.tx() as c:
                c.execute("UPDATE outbox SET published_at = ? WHERE seq = ?",
                          (self.clock.iso(), r["seq"]))  # fmt: skip
        return len(rows)

    def pending(self) -> int:
        return (
            self.store.read().execute("SELECT COUNT(*) FROM outbox WHERE published_at IS NULL").fetchone()[0]
        )
