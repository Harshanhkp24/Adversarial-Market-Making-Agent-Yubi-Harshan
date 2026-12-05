"""Hard pre-trade and activation risk gate with open-order reservation."""

from __future__ import annotations

from dataclasses import dataclass

from mm.registry import OrderRegistry
from mm.types import Account, Order, Side


@dataclass(frozen=True)
class RiskConfig:
    q_max: int = 20
    max_notional_ticks: int | None = None
    max_open_orders: int = 8
    tick_size: int = 1
    passive_only: bool = True


@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    clipped_qty: int
    reason: str | None = None


class RiskGate:
    """Enforces inventory, open-order reservation, notional, alignment, and crossing limits."""

    def __init__(self, config: RiskConfig) -> None:
        if config.q_max < 1:
            raise ValueError("q_max must be >= 1")
        if config.max_open_orders < 1:
            raise ValueError("max_open_orders must be >= 1")
        if config.tick_size < 1:
            raise ValueError("tick_size must be >= 1")
        self.config = config

    def check_submit(
        self,
        order: Order,
        registry: OrderRegistry,
        account: Account,
        best_bid: int | None,
        best_ask: int | None,
        mark_ticks: float | None,
    ) -> RiskDecision:
        return self._check_order(order, registry, account, best_bid, best_ask, mark_ticks)

    def check_activate(
        self,
        order: Order,
        registry: OrderRegistry,
        account: Account,
        best_bid: int | None,
        best_ask: int | None,
        mark_ticks: float | None,
    ) -> RiskDecision:
        return self._check_order(order, registry, account, best_bid, best_ask, mark_ticks)

    def breach_cancels(
        self,
        agent_id: str,
        registry: OrderRegistry,
        account: Account,
        mark_ticks: float | None,
    ) -> list[int]:
        """Return live order ids on risk-increasing sides if hard limits are exceeded."""
        live = registry.live_orders(agent_id)
        cancel_ids: list[int] = []
        resting_bid = sum(o.remaining for o in live if o.side is Side.BUY)
        resting_ask = sum(o.remaining for o in live if o.side is Side.SELL)

        buy_over = account.inventory + resting_bid > self.config.q_max
        sell_over = -account.inventory + resting_ask > self.config.q_max

        if self.config.max_notional_ticks is not None and mark_ticks is not None:
            bid_notional = account.inventory * mark_ticks + sum(
                o.price * o.remaining for o in live if o.side is Side.BUY
            )
            ask_notional = -account.inventory * mark_ticks + sum(
                o.price * o.remaining for o in live if o.side is Side.SELL
            )
            if bid_notional > self.config.max_notional_ticks:
                buy_over = True
            if ask_notional > self.config.max_notional_ticks:
                sell_over = True

        if buy_over:
            cancel_ids.extend(o.order_id for o in live if o.side is Side.BUY)
        if sell_over:
            cancel_ids.extend(o.order_id for o in live if o.side is Side.SELL)
        return cancel_ids

    def available_capacity(
        self,
        agent_id: str,
        side: Side,
        registry: OrderRegistry,
        account: Account,
        exclude_order_id: int | None = None,
    ) -> int:
        live = [
            o
            for o in registry.live_orders(agent_id)
            if o.order_id != exclude_order_id
        ]
        if side is Side.BUY:
            resting_bid = sum(o.remaining for o in live if o.side is Side.BUY)
            return self.config.q_max - account.inventory - resting_bid
        resting_ask = sum(o.remaining for o in live if o.side is Side.SELL)
        return self.config.q_max + account.inventory - resting_ask

    def _check_order(
        self,
        order: Order,
        registry: OrderRegistry,
        account: Account,
        best_bid: int | None,
        best_ask: int | None,
        mark_ticks: float | None,
    ) -> RiskDecision:
        if order.remaining <= 0 or order.price <= 0:
            return RiskDecision(False, 0, "non_positive_price_or_qty")
        if order.price % self.config.tick_size != 0:
            return RiskDecision(False, 0, "tick_misaligned")

        live = [
            o
            for o in registry.live_orders(order.agent_id)
            if o.order_id != order.order_id
        ]
        if len(live) >= self.config.max_open_orders:
            return RiskDecision(False, 0, "max_open_orders")

        if self.config.passive_only:
            if order.side is Side.BUY:
                if best_ask is not None and order.price >= best_ask:
                    return RiskDecision(False, 0, "crosses_book")
                min_own_ask = min(
                    (o.price for o in live if o.side is Side.SELL), default=None
                )
                if min_own_ask is not None and order.price >= min_own_ask:
                    return RiskDecision(False, 0, "self_cross")
            else:
                if best_bid is not None and order.price <= best_bid:
                    return RiskDecision(False, 0, "crosses_book")
                max_own_bid = max(
                    (o.price for o in live if o.side is Side.BUY), default=None
                )
                if max_own_bid is not None and order.price <= max_own_bid:
                    return RiskDecision(False, 0, "self_cross")

        if order.side is Side.BUY:
            resting_same = sum(o.remaining for o in live if o.side is Side.BUY)
            cap = self.config.q_max - account.inventory - resting_same
        else:
            resting_same = sum(o.remaining for o in live if o.side is Side.SELL)
            cap = self.config.q_max + account.inventory - resting_same

        if cap <= 0:
            return RiskDecision(False, 0, "inventory_reservation_limit")

        clipped = min(order.remaining, cap)

        if self.config.max_notional_ticks is not None:
            ref = mark_ticks if mark_ticks is not None else float(order.price)
            if order.side is Side.BUY:
                used_notional = account.inventory * ref + sum(
                    o.price * o.remaining for o in live if o.side is Side.BUY
                )
            else:
                used_notional = -account.inventory * ref + sum(
                    o.price * o.remaining for o in live if o.side is Side.SELL
                )
            notional_cap = self.config.max_notional_ticks - used_notional
            max_qty_notional = int(notional_cap // order.price)
            if max_qty_notional <= 0:
                return RiskDecision(False, 0, "notional_reservation_limit")
            clipped = min(clipped, max_qty_notional)

        return RiskDecision(True, clipped, None)
