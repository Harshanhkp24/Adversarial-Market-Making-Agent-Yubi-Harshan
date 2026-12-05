"""Deterministic order/cancel latency queue."""

from __future__ import annotations

import heapq
from dataclasses import dataclass


@dataclass(frozen=True, order=True)
class QueuedAction:
    deliver_step: int
    seq: int
    kind: str
    order_id: int


class LatencyQueue:
    """Schedules order activations and cancels with a configurable step delay.

    When delay_steps == 0, items mature on the same step (zero-delay mode).
    """

    def __init__(self, delay_steps: int = 0) -> None:
        if delay_steps < 0:
            raise ValueError("delay_steps must be non-negative")
        self.delay_steps = delay_steps
        self._heap: list[QueuedAction] = []
        self._seq = 0

    def enqueue_activate(self, order_id: int, current_step: int) -> int:
        deliver = current_step + self.delay_steps
        heapq.heappush(self._heap, QueuedAction(deliver, self._seq, "activate", order_id))
        self._seq += 1
        return deliver

    def enqueue_cancel(self, order_id: int, current_step: int) -> int:
        deliver = current_step + self.delay_steps
        heapq.heappush(self._heap, QueuedAction(deliver, self._seq, "cancel", order_id))
        self._seq += 1
        return deliver

    def pop_ready(self, current_step: int) -> list[QueuedAction]:
        ready: list[QueuedAction] = []
        while self._heap and self._heap[0].deliver_step <= current_step:
            ready.append(heapq.heappop(self._heap))
        return ready

    def clear(self) -> None:
        self._heap.clear()

    def __len__(self) -> int:
        return len(self._heap)
