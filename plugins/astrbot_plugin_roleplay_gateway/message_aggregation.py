"""Per-conversation input collection; clocks are injectable for boundary tests."""
from dataclasses import dataclass
import asyncio
import math


@dataclass(frozen=True)
class AggregationSettings:
    enabled: bool = False
    quiet_seconds: float = 7
    max_seconds: float = 20

    def __post_init__(self):
        if type(self.enabled) is not bool:
            raise ValueError('invalid_aggregation')
        for value in (self.quiet_seconds, self.max_seconds):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= 120:
                raise ValueError('invalid_aggregation')
        if self.max_seconds < self.quiet_seconds:
            raise ValueError('invalid_aggregation')

    @classmethod
    def from_mapping(cls, value):
        if not isinstance(value, dict) or set(value) - {'enabled', 'quiet_seconds', 'max_seconds'}:
            raise ValueError('invalid_aggregation')
        return cls(**value)


class AggregationWindow:
    def __init__(self, first, settings, *, now):
        self.settings = settings
        self.started = self.last = now
        self.items = [first]
        self.ids = {str(first.incoming_message_id)}
        self.frozen = False
        self.changed = asyncio.Event()

    @property
    def deadline(self):
        return min(self.last + self.settings.quiet_seconds, self.started + self.settings.max_seconds)

    def append(self, event, *, now):
        identity = str(event.incoming_message_id)
        if self.frozen or now >= self.deadline or identity in self.ids:
            return False
        self.items.append(event)
        self.ids.add(identity)
        self.last = now
        self.changed.set()
        return True

    def freeze(self):
        self.frozen = True
        return tuple(self.items)

    async def collect(self):
        loop = asyncio.get_running_loop()
        while not self.frozen:
            remaining = self.deadline - loop.time()
            if remaining <= 0:
                break
            self.changed.clear()
            try:
                await asyncio.wait_for(self.changed.wait(), remaining)
            except TimeoutError:
                break
        return self.freeze()
