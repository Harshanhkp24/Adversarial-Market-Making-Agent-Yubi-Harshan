"""Seeded synthetic market state and counterparty agents on AgentProtocol."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from mm.types import BookView, Fill, OrderIntent, Side


@dataclass
class LatentMarketState:
    """Hidden fundamental process visible only to informed flow, never to BookView."""

    fair_value: float = 1000.0
    drift: float = 0.0
    step_vol: float = 0.35
    drift_ar: float = 0.85
    drift_shock_std: float = 0.05
    jump_prob: float = 0.0
    jump_scale: float = 0.0
    last_jump: float = 0.0

    def step(self, _t: int, rng: np.random.Generator) -> None:
        self.drift = self.drift_ar * self.drift + float(
            rng.normal(0.0, self.drift_shock_std)
        )
        jump = 0.0
        if self.jump_prob > 0.0 and float(rng.random()) < self.jump_prob:
            direction = 1.0 if float(rng.random()) >= 0.5 else -1.0
            jump = direction * float(rng.uniform(0.7, 1.3)) * self.jump_scale
        self.last_jump = jump
        noise = float(rng.normal(0.0, self.step_vol))
        self.fair_value = max(50.0, self.fair_value + self.drift + noise + jump)


class NaiveMM:
    """Symmetric fixed-spread baseline market maker with no toxicity or AS skew."""

    def __init__(
        self,
        agent_id: str = "naive_mm",
        half_spread_ticks: int = 1,
        qty: int = 3,
        q_max: int = 20,
    ) -> None:
        self.agent_id = agent_id
        self.half_spread_ticks = half_spread_ticks
        self.qty = qty
        self.q_max = q_max

    def on_event(
        self,
        book_view: BookView,
        own_fills: tuple[Fill, ...],
        t: int,
    ) -> list[OrderIntent]:
        del own_fills, t
        intents: list[OrderIntent] = []

        if (
            book_view.best_bid is not None
            and book_view.best_ask is not None
            and book_view.best_bid >= book_view.best_ask
        ):
            for o in book_view.own_open_orders:
                intents.append(OrderIntent.cancel(o.order_id))
            return intents

        if (
            book_view.best_bid is not None
            and book_view.best_ask is not None
            and book_view.best_bid < book_view.best_ask
        ):
            mid = 0.5 * (book_view.best_bid + book_view.best_ask)
        elif book_view.last_trade is not None:
            mid = float(book_view.last_trade)
        else:
            for o in book_view.own_open_orders:
                intents.append(OrderIntent.cancel(o.order_id))
            return intents

        bid_px = max(1, int(round(mid - self.half_spread_ticks)))
        ask_px = max(bid_px + 1, int(round(mid + self.half_spread_ticks)))
        if book_view.best_ask is not None and bid_px >= book_view.best_ask:
            bid_px = book_view.best_ask - 1
        if book_view.best_bid is not None and ask_px <= book_view.best_bid:
            ask_px = book_view.best_bid + 1

        q = book_view.inventory
        bid_qty = min(self.qty, max(0, self.q_max - q))
        ask_qty = min(self.qty, max(0, self.q_max + q))
        if bid_px < 1 or bid_px >= ask_px:
            bid_qty = 0
        if book_view.best_ask is not None and bid_px >= book_view.best_ask:
            bid_qty = 0
        if book_view.best_bid is not None and ask_px <= book_view.best_bid:
            ask_qty = 0

        bids = [o for o in book_view.own_open_orders if o.side is Side.BUY]
        asks = [o for o in book_view.own_open_orders if o.side is Side.SELL]

        if bid_qty <= 0:
            intents.extend(OrderIntent.cancel(o.order_id) for o in bids)
        elif not (len(bids) == 1 and bids[0].price == bid_px and bids[0].remaining == bid_qty):
            intents.extend(OrderIntent.cancel(o.order_id) for o in bids)
            intents.append(OrderIntent.place(Side.BUY, bid_px, bid_qty))

        if ask_qty <= 0:
            intents.extend(OrderIntent.cancel(o.order_id) for o in asks)
        elif not (len(asks) == 1 and asks[0].price == ask_px and asks[0].remaining == ask_qty):
            intents.extend(OrderIntent.cancel(o.order_id) for o in asks)
            intents.append(OrderIntent.place(Side.SELL, ask_px, ask_qty))

        return intents


class UninformedFlowAgent:
    """Poisson noise flow: seeds initial liquidity when empty, then sends balanced flow."""

    def __init__(
        self,
        agent_id: str,
        rng: np.random.Generator,
        initial_price: int = 1000,
        arrival_rate: float = 1.4,
        passive_prob: float = 0.35,
        min_qty: int = 1,
        max_qty: int = 3,
    ) -> None:
        self.agent_id = agent_id
        self.rng = rng
        self.initial_price = initial_price
        self.arrival_rate = arrival_rate
        self.passive_prob = passive_prob
        self.min_qty = min_qty
        self.max_qty = max_qty

    def on_event(
        self,
        book_view: BookView,
        own_fills: tuple[Fill, ...],
        t: int,
    ) -> list[OrderIntent]:
        del own_fills, t
        intents: list[OrderIntent] = [
            OrderIntent.cancel(o.order_id) for o in book_view.own_open_orders
        ]

        # Bootstrap empty or one-sided book without reading latent fair value.
        if book_view.best_bid is None or book_view.best_ask is None:
            anchor = book_view.last_trade if book_view.last_trade is not None else self.initial_price
            if book_view.best_bid is None:
                intents.append(OrderIntent.place(Side.BUY, max(1, anchor - 2), 3))
            if book_view.best_ask is None:
                intents.append(OrderIntent.place(Side.SELL, anchor + 2, 3))
            return intents

        avail_bid = book_view.bid_size or 0
        avail_ask = book_view.ask_size or 0
        n_arrivals = int(self.rng.poisson(self.arrival_rate))
        for _ in range(n_arrivals):
            side = Side.BUY if float(self.rng.random()) < 0.5 else Side.SELL
            qty = int(self.rng.integers(self.min_qty, self.max_qty + 1))
            if float(self.rng.random()) < self.passive_prob:
                if side is Side.BUY:
                    px = max(1, book_view.best_bid - 1)
                else:
                    px = book_view.best_ask + 1
                intents.append(OrderIntent.place(side, px, qty))
            else:
                if side is Side.BUY and avail_ask > 0:
                    take = min(qty, avail_ask)
                    avail_ask -= take
                    intents.append(OrderIntent.place(Side.BUY, book_view.best_ask, take))
                elif side is Side.SELL and avail_bid > 0:
                    take = min(qty, avail_bid)
                    avail_bid -= take
                    intents.append(OrderIntent.place(Side.SELL, book_view.best_bid, take))
        return intents


class InformedFlowAgent:
    """Toxic counterparty observing hidden fair value and drift via constructor only."""

    def __init__(
        self,
        agent_id: str,
        latent: LatentMarketState,
        rng: np.random.Generator,
        edge_ticks: float = 0.8,
        drift_horizon: float = 3.0,
        arrival_prob: float = 0.7,
        min_qty: int = 1,
        max_qty: int = 4,
    ) -> None:
        self.agent_id = agent_id
        self.latent = latent
        self.rng = rng
        self.edge_ticks = edge_ticks
        self.drift_horizon = drift_horizon
        self.arrival_prob = arrival_prob
        self.min_qty = min_qty
        self.max_qty = max_qty

    def on_event(
        self,
        book_view: BookView,
        own_fills: tuple[Fill, ...],
        t: int,
    ) -> list[OrderIntent]:
        del own_fills, t
        intents: list[OrderIntent] = [
            OrderIntent.cancel(o.order_id) for o in book_view.own_open_orders
        ]
        if float(self.rng.random()) >= self.arrival_prob:
            return intents

        signal = self.latent.fair_value + self.drift_horizon * self.latent.drift
        qty = int(self.rng.integers(self.min_qty, self.max_qty + 1))

        if (
            book_view.best_ask is not None
            and signal > book_view.best_ask + self.edge_ticks
        ):
            take_qty = min(qty, book_view.ask_size or qty)
            intents.append(OrderIntent.place(Side.BUY, book_view.best_ask, take_qty))
        elif (
            book_view.best_bid is not None
            and signal < book_view.best_bid - self.edge_ticks
        ):
            take_qty = min(qty, book_view.bid_size or qty)
            intents.append(OrderIntent.place(Side.SELL, book_view.best_bid, take_qty))
        return intents


class HerdingFlowAgent:
    """Momentum chaser reacting strictly to recent public prints."""

    def __init__(
        self,
        agent_id: str,
        rng: np.random.Generator,
        trigger_imbalance: int = 3,
        follow_prob: float = 0.65,
        qty: int = 2,
    ) -> None:
        self.agent_id = agent_id
        self.rng = rng
        self.trigger_imbalance = trigger_imbalance
        self.follow_prob = follow_prob
        self.qty = qty

    def on_event(
        self,
        book_view: BookView,
        own_fills: tuple[Fill, ...],
        t: int,
    ) -> list[OrderIntent]:
        del own_fills, t
        intents: list[OrderIntent] = [
            OrderIntent.cancel(o.order_id) for o in book_view.own_open_orders
        ]
        net = sum(
            p.size if p.aggressor_side is Side.BUY else -p.size
            for p in book_view.new_prints
        )
        if abs(net) < self.trigger_imbalance:
            return intents
        if float(self.rng.random()) >= self.follow_prob:
            return intents

        if net > 0 and book_view.best_ask is not None:
            take_qty = min(self.qty, book_view.ask_size or self.qty)
            intents.append(OrderIntent.place(Side.BUY, book_view.best_ask, take_qty))
        elif net < 0 and book_view.best_bid is not None:
            take_qty = min(self.qty, book_view.bid_size or self.qty)
            intents.append(OrderIntent.place(Side.SELL, book_view.best_bid, take_qty))
        return intents


class DumpFlowAgent:
    """Executes sustained one-sided dump waves to stress inventory and toxicity controls."""

    def __init__(
        self,
        agent_id: str,
        rng: np.random.Generator,
        burst_prob: float = 0.02,
        burst_len: int = 8,
        burst_qty: int = 3,
        fixed_side: Side | None = None,
    ) -> None:
        self.agent_id = agent_id
        self.rng = rng
        self.burst_prob = burst_prob
        self.burst_len = burst_len
        self.burst_qty = burst_qty
        self.fixed_side = fixed_side
        self._remaining = 0
        self._side: Side = Side.SELL

    def on_event(
        self,
        book_view: BookView,
        own_fills: tuple[Fill, ...],
        t: int,
    ) -> list[OrderIntent]:
        del own_fills, t
        intents: list[OrderIntent] = [
            OrderIntent.cancel(o.order_id) for o in book_view.own_open_orders
        ]
        if self._remaining == 0 and float(self.rng.random()) < self.burst_prob:
            self._remaining = self.burst_len
            if self.fixed_side is not None:
                self._side = self.fixed_side
            else:
                self._side = Side.BUY if float(self.rng.random()) < 0.5 else Side.SELL

        if self._remaining > 0:
            self._remaining -= 1
            if self._side is Side.BUY and book_view.best_ask is not None:
                take_qty = min(self.burst_qty, book_view.ask_size or self.burst_qty)
                intents.append(OrderIntent.place(Side.BUY, book_view.best_ask, take_qty))
            elif self._side is Side.SELL and book_view.best_bid is not None:
                take_qty = min(self.burst_qty, book_view.bid_size or self.burst_qty)
                intents.append(OrderIntent.place(Side.SELL, book_view.best_bid, take_qty))
        return intents
