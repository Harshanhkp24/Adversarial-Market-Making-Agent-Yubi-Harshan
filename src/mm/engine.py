"""Seeded discrete-step matching engine with price-time FIFO matching and risk/latency hooks."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Sequence

from mm.agent import AgentProtocol
from mm.book import PriceTimeLOB
from mm.latency import LatencyQueue
from mm.metrics import LedgerMetrics, compute_mark
from mm.registry import OrderRegistry
from mm.risk import RiskGate
from mm.types import (
    BOOK_STATES,
    DEAD_STATES,
    LIVE_STATES,
    Account,
    BookView,
    Fill,
    Order,
    OrderIntent,
    OrderState,
    OwnOrder,
    PublicPrint,
    Side,
)


class MatchingEngine:
    """Single-process matching engine keeping agent order stable and state causal."""

    def __init__(
        self,
        agents: Sequence[AgentProtocol],
        risk_gates: dict[str, RiskGate] | None = None,
        delay_steps: int = 0,
        dt: float = 0.1,
        horizon_steps: int = 2000,
        tick_value: float = 0.01,
        primary_agent_id: str = "mm",
        tracked_agent_ids: Sequence[str] | None = None,
        recent_print_window: int = 50,
        markout_horizons: tuple[int, ...] = (1, 5, 20),
        step_hook: Callable[[int], None] | None = None,
    ) -> None:
        self.agents: list[AgentProtocol] = list(agents)
        self.agent_ids: set[str] = {a.agent_id for a in self.agents}
        if len(self.agent_ids) != len(self.agents):
            raise ValueError("Duplicate agent_id in registration")

        self.risk_gates: dict[str, RiskGate] = dict(risk_gates or {})
        self.registry = OrderRegistry()
        self.lob = PriceTimeLOB()
        self.latency = LatencyQueue(delay_steps=delay_steps)
        self.dt = dt
        self.horizon_steps = horizon_steps
        self.tick_value = tick_value
        self.primary_agent_id = primary_agent_id
        self.step_hook = step_hook

        self.accounts: dict[str, Account] = {a.agent_id: Account() for a in self.agents}
        tracked = list(tracked_agent_ids) if tracked_agent_ids is not None else [primary_agent_id]
        self.metrics: dict[str, LedgerMetrics] = {
            aid: LedgerMetrics(
                agent_id=aid,
                tick_value=tick_value,
                markout_horizons=markout_horizons,
            )
            for aid in tracked
            if aid in self.accounts
        }

        self.last_trade: int | None = None
        self.current_mark: float | None = None
        self._next_print_id = 1
        self._recent_prints: deque[PublicPrint] = deque(maxlen=recent_print_window)
        self._pending_fills: dict[str, list[Fill]] = {a.agent_id: [] for a in self.agents}
        self._unseen_prints: dict[str, list[PublicPrint]] = {
            a.agent_id: [] for a in self.agents
        }
        self.total_events = 0
        self.wall_seconds = 0.0

    @property
    def primary_metrics(self) -> LedgerMetrics:
        return self.metrics[self.primary_agent_id]

    def run(self, n_steps: int | None = None) -> dict[str, object]:
        steps = self.horizon_steps if n_steps is None else n_steps
        t0 = time.perf_counter()
        for t in range(steps):
            self.step(t)
        self.wall_seconds += time.perf_counter() - t0
        return self.summary()

    def step(self, t: int) -> None:
        if self.step_hook is not None:
            self.step_hook(t)

        # Process any matured latency actions before agent callbacks.
        if self.latency.delay_steps > 0:
            for action in self.latency.pop_ready(t):
                self._execute_queued_action(action.kind, action.order_id, t)

        time_s = t * self.dt
        tau = max(0.0, (self.horizon_steps - t) * self.dt)

        # Stable registration order: never reshuffled.
        for agent in self.agents:
            aid = agent.agent_id
            own_fills = tuple(self._pending_fills[aid])
            self._pending_fills[aid].clear()
            new_prints = tuple(self._unseen_prints[aid])
            self._unseen_prints[aid].clear()

            view = self._build_book_view(
                agent_id=aid,
                step=t,
                time_s=time_s,
                tau=tau,
                own_fills=own_fills,
                new_prints=new_prints,
            )

            t_dec0 = time.perf_counter_ns()
            intents = agent.on_event(view, own_fills, t)
            t_dec1 = time.perf_counter_ns()
            if aid in self.metrics:
                self.metrics[aid].record_decision_ns(t_dec1 - t_dec0)

            self._process_intents(aid, intents, t)

        # Enforce hard breach pull on risk-gated agents after step activity.
        for aid, gate in self.risk_gates.items():
            mark = compute_mark(
                self.lob.best_bid, self.lob.best_ask, self.last_trade, self.current_mark
            )
            for oid in gate.breach_cancels(aid, self.registry, self.accounts[aid], mark):
                self._cancel_now(oid)

        self.current_mark = compute_mark(
            self.lob.best_bid, self.lob.best_ask, self.last_trade, self.current_mark
        )
        for aid, m in self.metrics.items():
            m.record_step(
                step=t,
                dt_s=self.dt,
                account=self.accounts[aid],
                best_bid=self.lob.best_bid,
                best_ask=self.lob.best_ask,
                last_trade=self.last_trade,
            )
        self.total_events += 1

    def _build_book_view(
        self,
        agent_id: str,
        step: int,
        time_s: float,
        tau: float,
        own_fills: tuple[Fill, ...],
        new_prints: tuple[PublicPrint, ...],
    ) -> BookView:
        best_bid = self.lob.best_bid
        best_ask = self.lob.best_ask
        bid_size = (
            sum(
                self.registry.get(oid).remaining
                for oid in self.lob.ids_at(Side.BUY, best_bid)
            )
            if best_bid is not None
            else None
        )
        ask_size = (
            sum(
                self.registry.get(oid).remaining
                for oid in self.lob.ids_at(Side.SELL, best_ask)
            )
            if best_ask is not None
            else None
        )
        own_orders = tuple(
            OwnOrder(
                order_id=o.order_id,
                side=o.side,
                price=o.price,
                remaining=o.remaining,
                state=o.state,
            )
            for o in self.registry.live_orders(agent_id)
        )
        acct = self.accounts[agent_id]
        return BookView(
            step=step,
            time_s=time_s,
            tau=tau,
            best_bid=best_bid,
            best_ask=best_ask,
            bid_size=bid_size,
            ask_size=ask_size,
            last_trade=self.last_trade,
            recent_prints=tuple(self._recent_prints),
            new_prints=new_prints,
            own_open_orders=own_orders,
            own_fills=own_fills,
            inventory=acct.inventory,
            cash_ticks=acct.cash_ticks,
        )

    def _process_intents(
        self, agent_id: str, intents: list[OrderIntent], step: int
    ) -> None:
        for intent in intents:
            self.total_events += 1
            if intent.action == "cancel":
                if intent.order_id is None:
                    continue
                order = self.registry.get(intent.order_id)
                if order.agent_id != agent_id:
                    continue
                if order.state not in LIVE_STATES:
                    continue
                if self.latency.delay_steps == 0:
                    self._cancel_now(order.order_id)
                else:
                    self.latency.enqueue_cancel(order.order_id, step)
            elif intent.action == "place":
                if (
                    intent.side is None
                    or intent.price is None
                    or intent.qty is None
                    or intent.qty < 1
                ):
                    continue
                order = self.registry.create(
                    agent_id=agent_id,
                    side=intent.side,
                    price=intent.price,
                    qty=intent.qty,
                    created_step=step,
                )
                if agent_id in self.metrics:
                    self.metrics[agent_id].record_submission(intent.qty)

                gate = self.risk_gates.get(agent_id)
                if gate is not None:
                    mark = compute_mark(
                        self.lob.best_bid,
                        self.lob.best_ask,
                        self.last_trade,
                        self.current_mark,
                    )
                    decision = gate.check_submit(
                        order=order,
                        registry=self.registry,
                        account=self.accounts[agent_id],
                        best_bid=self.lob.best_bid,
                        best_ask=self.lob.best_ask,
                        mark_ticks=mark,
                    )
                    if not decision.approved:
                        self.registry.reject_new(order.order_id)
                        continue
                    if decision.clipped_qty < order.remaining:
                        self.registry.clip(order.order_id, decision.clipped_qty)
                elif order.price <= 0:
                    self.registry.reject_new(order.order_id)
                    continue

                if self.latency.delay_steps == 0:
                    self.registry.to_open_from_new(order.order_id)
                    self._match_and_rest(order, step)
                else:
                    self.registry.to_pending(order.order_id)
                    self.latency.enqueue_activate(order.order_id, step)

    def _execute_queued_action(self, kind: str, order_id: int, step: int) -> None:
        if kind == "cancel":
            self._cancel_now(order_id)
        elif kind == "activate":
            order = self.registry.get(order_id)
            if order.state is not OrderState.PENDING:
                return
            gate = self.risk_gates.get(order.agent_id)
            if gate is not None:
                mark = compute_mark(
                    self.lob.best_bid,
                    self.lob.best_ask,
                    self.last_trade,
                    self.current_mark,
                )
                decision = gate.check_activate(
                    order=order,
                    registry=self.registry,
                    account=self.accounts[order.agent_id],
                    best_bid=self.lob.best_bid,
                    best_ask=self.lob.best_ask,
                    mark_ticks=mark,
                )
                if not decision.approved:
                    self.registry.reject_pending(order_id)
                    return
                if decision.clipped_qty < order.remaining:
                    self.registry.clip(order_id, decision.clipped_qty)
            self.registry.to_open_from_pending(order_id)
            self._match_and_rest(order, step)

    def _cancel_now(self, order_id: int) -> bool:
        order = self.registry.get(order_id)
        was_on_book = order.state in BOOK_STATES
        if not self.registry.try_cancel(order_id):
            return False
        if was_on_book:
            self.lob.remove(order.side, order.price, order_id)
        return True

    def _match_and_rest(self, order: Order, step: int) -> None:
        if order.side is Side.BUY:
            while (
                order.remaining > 0
                and self.lob.best_ask is not None
                and self.lob.best_ask <= order.price
            ):
                level_price = self.lob.best_ask
                passive_id = self.lob.peek(Side.SELL, level_price)
                if passive_id is None:
                    break
                passive = self.registry.get(passive_id)
                if passive.remaining <= 0 or passive.state in DEAD_STATES:
                    # Refuse to trade dead/zero-remaining queued order id.
                    self.lob.pop_front(Side.SELL, level_price)
                    continue
                self._execute_trade(aggressor=order, passive=passive, step=step)
                if passive.remaining == 0:
                    self.lob.pop_front(Side.SELL, level_price)
        else:
            while (
                order.remaining > 0
                and self.lob.best_bid is not None
                and self.lob.best_bid >= order.price
            ):
                level_price = self.lob.best_bid
                passive_id = self.lob.peek(Side.BUY, level_price)
                if passive_id is None:
                    break
                passive = self.registry.get(passive_id)
                if passive.remaining <= 0 or passive.state in DEAD_STATES:
                    self.lob.pop_front(Side.BUY, level_price)
                    continue
                self._execute_trade(aggressor=order, passive=passive, step=step)
                if passive.remaining == 0:
                    self.lob.pop_front(Side.BUY, level_price)

        if order.remaining > 0 and order.state in BOOK_STATES:
            self.lob.add(order.side, order.price, order.order_id)

    def _execute_trade(self, aggressor: Order, passive: Order, step: int) -> None:
        trade_qty = min(aggressor.remaining, passive.remaining)
        trade_price = passive.price

        self.registry.fill(passive.order_id, trade_qty)
        self.registry.fill(aggressor.order_id, trade_qty)

        agg_acct = self.accounts[aggressor.agent_id]
        pas_acct = self.accounts[passive.agent_id]

        if aggressor.side is Side.BUY:
            agg_acct.cash_ticks -= trade_price * trade_qty
            agg_acct.inventory += trade_qty
            pas_acct.cash_ticks += trade_price * trade_qty
            pas_acct.inventory -= trade_qty
        else:
            agg_acct.cash_ticks += trade_price * trade_qty
            agg_acct.inventory -= trade_qty
            pas_acct.cash_ticks -= trade_price * trade_qty
            pas_acct.inventory += trade_qty

        self.last_trade = trade_price
        self.current_mark = compute_mark(
            self.lob.best_bid, self.lob.best_ask, self.last_trade, self.current_mark
        )

        agg_fill = Fill(
            order_id=aggressor.order_id,
            agent_id=aggressor.agent_id,
            side=aggressor.side,
            price=trade_price,
            qty=trade_qty,
            aggressor=True,
            step=step,
        )
        pas_fill = Fill(
            order_id=passive.order_id,
            agent_id=passive.agent_id,
            side=passive.side,
            price=trade_price,
            qty=trade_qty,
            aggressor=False,
            step=step,
        )
        self._pending_fills[aggressor.agent_id].append(agg_fill)
        self._pending_fills[passive.agent_id].append(pas_fill)

        if aggressor.agent_id in self.metrics:
            self.metrics[aggressor.agent_id].on_fill(
                agg_fill, agg_acct, self.current_mark
            )
        if passive.agent_id in self.metrics:
            self.metrics[passive.agent_id].on_fill(
                pas_fill, pas_acct, self.current_mark
            )

        pub = PublicPrint(
            print_id=self._next_print_id,
            price=trade_price,
            size=trade_qty,
            aggressor_side=aggressor.side,
            step=step,
        )
        self._next_print_id += 1
        self._recent_prints.append(pub)
        for aid in self._unseen_prints:
            self._unseen_prints[aid].append(pub)
        self.total_events += 1

    def summary(self) -> dict[str, object]:
        return {
            aid: m.summary(total_events=self.total_events, wall_seconds=self.wall_seconds)
            for aid, m in self.metrics.items()
        }
