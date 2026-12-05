"""Order lifecycle, separate from the price-time queues."""

from __future__ import annotations

from mm.types import DEAD_STATES, LIVE_STATES, IllegalTransition, Order, OrderState, Side


class OrderRegistry:
    def __init__(self) -> None:
        self._orders: dict[int, Order] = {}
        self._by_agent: dict[str, list[int]] = {}
        self._live_by_agent: dict[str, dict[int, None]] = {}
        self._next_id = 1

    def create(
        self,
        agent_id: str,
        side: Side,
        price: int,
        qty: int,
        created_step: int,
    ) -> Order:
        if qty < 1:
            raise IllegalTransition("qty")
        order = Order(
            order_id=self._next_id,
            agent_id=agent_id,
            side=side,
            price=price,
            qty=qty,
            remaining=qty,
            filled=0,
            state=OrderState.NEW,
            created_step=created_step,
        )
        self._next_id += 1
        self._orders[order.order_id] = order
        self._by_agent.setdefault(agent_id, []).append(order.order_id)
        return order

    def get(self, order_id: int) -> Order:
        return self._orders[order_id]

    def live_orders(self, agent_id: str) -> list[Order]:
        live_ids = self._live_by_agent.get(agent_id)
        if not live_ids:
            return []
        return [self._orders[oid] for oid in live_ids]

    def all_orders(self) -> list[Order]:
        return list(self._orders.values())

    def clip(self, order_id: int, new_remaining: int) -> None:
        order = self._orders[order_id]
        if order.state not in (OrderState.NEW, OrderState.PENDING):
            raise IllegalTransition(f"clip from {order.state.value}")
        if order.filled != 0 or new_remaining <= 0 or new_remaining > order.remaining:
            raise IllegalTransition("clip qty")
        order.remaining = new_remaining
        order.qty = new_remaining

    def to_pending(self, order_id: int) -> None:
        self._move(order_id, OrderState.NEW, OrderState.PENDING)
        order = self._orders[order_id]
        self._live_by_agent.setdefault(order.agent_id, {})[order_id] = None

    def to_open_from_new(self, order_id: int) -> None:
        self._move(order_id, OrderState.NEW, OrderState.OPEN)
        order = self._orders[order_id]
        self._live_by_agent.setdefault(order.agent_id, {})[order_id] = None

    def to_open_from_pending(self, order_id: int) -> None:
        self._move(order_id, OrderState.PENDING, OrderState.OPEN)

    def reject_new(self, order_id: int) -> None:
        self._move(order_id, OrderState.NEW, OrderState.REJECTED)

    def reject_pending(self, order_id: int) -> None:
        self._move(order_id, OrderState.PENDING, OrderState.REJECTED)
        order = self._orders[order_id]
        live = self._live_by_agent.get(order.agent_id)
        if live is not None:
            live.pop(order_id, None)

    def fill(self, order_id: int, qty: int) -> None:
        order = self._orders[order_id]
        if order.state not in (OrderState.OPEN, OrderState.PARTIALLY_FILLED):
            raise IllegalTransition(f"fill from {order.state.value}")
        if qty <= 0 or qty > order.remaining:
            raise IllegalTransition("fill qty")
        order.remaining -= qty
        order.filled += qty
        if order.remaining == 0:
            order.state = OrderState.FILLED
            live = self._live_by_agent.get(order.agent_id)
            if live is not None:
                live.pop(order_id, None)
        else:
            order.state = OrderState.PARTIALLY_FILLED

    def try_cancel(self, order_id: int) -> bool:
        order = self._orders.get(order_id)
        if order is None or order.state not in LIVE_STATES:
            return False
        order.remaining = 0
        order.state = OrderState.CANCELED
        live = self._live_by_agent.get(order.agent_id)
        if live is not None:
            live.pop(order_id, None)
        return True

    def cancel(self, order_id: int) -> None:
        if not self.try_cancel(order_id):
            state = self._orders[order_id].state if order_id in self._orders else None
            raise IllegalTransition(f"cancel from {state}")

    def _move(self, order_id: int, src: OrderState, dst: OrderState) -> None:
        order = self._orders[order_id]
        if order.state is not src or order.state in DEAD_STATES:
            raise IllegalTransition(f"{order.state.value} -> {dst.value}")
        order.state = dst
