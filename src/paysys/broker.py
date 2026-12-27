"""An at-least-once event broker, like Kafka from a consumer's point of view.

Each topic is an append-only log. A consumer group sees every message until it acks it; an
unacked message is delivered again on the next poll (a consumer that crashes mid-processing
gets it again, FM-08). Faults for the simulation: duplicate a publish (FM-06) and deliver a
batch out of order (FM-07).
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field


@dataclass
class BrokerFaults:
    duplicate_publish: float = 0.0  # probability a publish is appended twice
    reorder: float = 0.0  # probability a poll returns its batch shuffled


@dataclass
class _Group:
    acked: set[int] = field(default_factory=set)


class Broker:
    def __init__(self, rng: random.Random | None = None, faults: BrokerFaults | None = None):
        self.topics: dict[str, list[dict]] = {}
        self.groups: dict[tuple[str, str], _Group] = {}
        self.rng = rng or random.Random(0)
        self.faults = faults or BrokerFaults()

    def publish(self, topic: str, payload: str) -> None:
        log = self.topics.setdefault(topic, [])
        event = json.loads(payload)
        log.append(event)
        if self.faults.duplicate_publish and self.rng.random() < self.faults.duplicate_publish:
            log.append(dict(event))

    def poll(self, topic: str, group: str, max_messages: int = 10) -> list[tuple[int, dict]]:
        g = self.groups.setdefault((topic, group), _Group())
        batch = [(i, e) for i, e in enumerate(self.topics.get(topic, [])) if i not in g.acked]
        batch = batch[:max_messages]
        if len(batch) > 1 and self.faults.reorder and self.rng.random() < self.faults.reorder:
            self.rng.shuffle(batch)
        return [(i, dict(e)) for i, e in batch]

    def ack(self, topic: str, group: str, offset: int) -> None:
        self.groups.setdefault((topic, group), _Group()).acked.add(offset)

    def lag(self, topic: str, group: str) -> int:
        g = self.groups.setdefault((topic, group), _Group())
        return sum(1 for i in range(len(self.topics.get(topic, []))) if i not in g.acked)
