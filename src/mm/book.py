"""Integer-tick limit order book. Queues store order ids; the registry owns quantity."""

from __future__ import annotations

from collections import deque

from mm.types import Side


class PriceTimeLOB:
    def __init__(self) -> None:
        self._levels: dict[Side, dict[int, deque[int]]] = {
            Side.BUY: {},
            Side.SELL: {},
        }
        self.best_bid: int | None = None
        self.best_ask: int | None = None

    def add(self, side: Side, price: int, order_id: int) -> None:
        levels = self._levels[side]
        queue = levels.get(price)
        if queue is None:
            queue = deque()
            levels[price] = queue
        queue.append(order_id)
        if side is Side.BUY:
            if self.best_bid is None or price > self.best_bid:
                self.best_bid = price
        elif self.best_ask is None or price < self.best_ask:
            self.best_ask = price

    def peek(self, side: Side, price: int) -> int | None:
        queue = self._levels[side].get(price)
        if not queue:
            return None
        return queue[0]

    def ids_at(self, side: Side, price: int) -> tuple[int, ...]:
        queue = self._levels[side].get(price)
        if not queue:
            return ()
        return tuple(queue)

    def pop_front(self, side: Side, price: int) -> int | None:
        queue = self._levels[side].get(price)
        if not queue:
            return None
        order_id = queue.popleft()
        if not queue:
            del self._levels[side][price]
            self._recompute(side)
        return order_id

    def remove(self, side: Side, price: int, order_id: int) -> bool:
        queue = self._levels[side].get(price)
        if not queue:
            return False
        try:
            queue.remove(order_id)
        except ValueError:
            return False
        if not queue:
            del self._levels[side][price]
            self._recompute(side)
        return True

    def level_count(self, side: Side, price: int) -> int:
        queue = self._levels[side].get(price)
        return len(queue) if queue else 0

    def _recompute(self, side: Side) -> None:
        levels = self._levels[side]
        if side is Side.BUY:
            self.best_bid = max(levels) if levels else None
        else:
            self.best_ask = min(levels) if levels else None
