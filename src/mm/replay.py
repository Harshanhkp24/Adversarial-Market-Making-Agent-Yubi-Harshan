"""Opt-in historical L1/L2/TRADE replay adapter with sequence-gap halt and queue haircut."""

from __future__ import annotations

import csv
import io
import math
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from mm.agent import AgentProtocol
from mm.book import PriceTimeLOB
from mm.latency import LatencyQueue
from mm.metrics import LedgerMetrics, compute_mark
from mm.registry import OrderRegistry
from mm.risk import RiskConfig, RiskGate
from mm.strategy import ASConfig, ASQuoter
from mm.ticks import TickConverter
from mm.types import (
    BOOK_STATES,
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


@dataclass(frozen=True)
class ReplayEvent:
    ts_ns: int
    event_type: str  # "L1", "L2", or "TRADE"
    seq: int | None = None
    side: Side | None = None
    price_ticks: int | None = None
    size: int | None = None
    bid_price_ticks: int | None = None
    bid_size: int | None = None
    ask_price_ticks: int | None = None
    ask_size: int | None = None
    aggressor_side: Side | None = None


def _opt_int(val: str) -> int | None:
    s = val.strip()
    return int(s) if s else None


def _opt_side(val: str) -> Side | None:
    s = val.strip().upper()
    if not s:
        return None
    return Side(s)


def _opt_ticks(val: str, converter: TickConverter) -> int | None:
    s = val.strip()
    return converter.to_ticks(s) if s else None


def load_replay_csv(
    csv_path: str | Path, converter: TickConverter | None = None
) -> list[ReplayEvent]:
    conv = converter or TickConverter("0.01")
    with Path(csv_path).open("r", encoding="utf-8", newline="") as fh:
        return load_replay_csv_text(fh.read(), conv)


def load_replay_csv_text(csv_text: str, converter: TickConverter | None = None) -> list[ReplayEvent]:
    """Parse normalized replay CSV text (also used by the dashboard upload endpoint)."""
    conv = converter or TickConverter("0.01")
    events: list[ReplayEvent] = []
    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames or not {"ts_ns", "event_type"}.issubset(reader.fieldnames):
        raise ValueError("CSV header must include ts_ns and event_type")
    for row in reader:
        etype = row["event_type"].strip().upper()
        if etype not in ("L1", "L2", "TRADE"):
            raise ValueError(f"Unsupported replay event_type: {etype!r}")
        events.append(
            ReplayEvent(
                ts_ns=int(row["ts_ns"].strip()),
                event_type=etype,
                seq=_opt_int(row.get("seq", "") or ""),
                side=_opt_side(row.get("side", "") or ""),
                price_ticks=_opt_ticks(row.get("price", "") or "", conv),
                size=_opt_int(row.get("size", "") or ""),
                bid_price_ticks=_opt_ticks(row.get("bid_price", "") or "", conv),
                bid_size=_opt_int(row.get("bid_size", "") or ""),
                ask_price_ticks=_opt_ticks(row.get("ask_price", "") or "", conv),
                ask_size=_opt_int(row.get("ask_size", "") or ""),
                aggressor_side=_opt_side(row.get("aggressor_side", "") or ""),
            )
        )
    return events


class ReplayAdapter:
    """Replays normalized historical L1/L2/TRADE events through RiskGate and LedgerMetrics."""

    def __init__(
        self,
        agent: AgentProtocol | None = None,
        risk_gate: RiskGate | None = None,
        delay_steps: int = 0,
        queue_haircut: float = 1.0,
        tick_value: float = 0.01,
        q_max: int = 20,
    ) -> None:
        if not 0.0 <= queue_haircut <= 1.0:
            raise ValueError("queue_haircut must be in [0, 1]")
        self.agent: AgentProtocol = agent or ASQuoter(
            agent_id="mm", config=ASConfig(q_max=q_max)
        )
        self.risk_gate = risk_gate or RiskGate(RiskConfig(q_max=q_max, passive_only=True))
        self.delay_steps = delay_steps
        self.queue_haircut = queue_haircut
        self.tick_value = tick_value

        self.registry = OrderRegistry()
        self.own_lob = PriceTimeLOB()
        self.latency = LatencyQueue(delay_steps=delay_steps)
        self.account = Account()
        self.metrics = LedgerMetrics(
            agent_id=self.agent.agent_id,
            tick_value=tick_value,
        )

        # Historical displayed book (kept separate from our own resting orders).
        self.hist_bids: dict[int, int] = {}
        self.hist_asks: dict[int, int] = {}
        self._l1_bid: tuple[int | None, int | None] = (None, None)
        self._l1_ask: tuple[int | None, int | None] = (None, None)
        self._has_l2 = False

        self._queue_ahead: dict[int, int] = {}
        self._pending_fills: list[Fill] = []
        self._new_prints: list[PublicPrint] = []
        self._recent_prints: deque[PublicPrint] = deque(maxlen=50)
        self._next_print_id = 1
        self.last_trade: int | None = None
        self.current_mark: float | None = None
        self.last_seq: int | None = None
        self.stream_valid = True
        self.stop_reason = "completed"
        self.processed_events = 0

    def _hist_bbo(self) -> tuple[int | None, int | None, int | None, int | None]:
        if self._has_l2:
            bb = max(self.hist_bids) if self.hist_bids else None
            bs = self.hist_bids.get(bb) if bb is not None else None
            ba = min(self.hist_asks) if self.hist_asks else None
            as_ = self.hist_asks.get(ba) if ba is not None else None
            return bb, bs, ba, as_
        return self._l1_bid[0], self._l1_bid[1], self._l1_ask[0], self._l1_ask[1]

    def _hist_size_at(self, side: Side, price: int) -> int:
        if self._has_l2:
            book = self.hist_bids if side is Side.BUY else self.hist_asks
            return book.get(price, 0)
        if side is Side.BUY and self._l1_bid[0] == price and self._l1_bid[1] is not None:
            return self._l1_bid[1]
        if side is Side.SELL and self._l1_ask[0] == price and self._l1_ask[1] is not None:
            return self._l1_ask[1]
        return 0

    def run(self, events: list[ReplayEvent]) -> dict[str, object]:
        t0 = time.perf_counter()
        if not events:
            return self._build_report(0.0)

        first_ts = events[0].ts_ns
        last_ts = events[-1].ts_ns
        prev_ts = first_ts

        for step, ev in enumerate(events):
            if ev.event_type == "L2" and ev.seq is not None:
                if self.last_seq is not None and ev.seq != self.last_seq + 1:
                    self.stream_valid = False
                    self.stop_reason = (
                        f"sequence_gap: expected {self.last_seq + 1}, got {ev.seq}"
                    )
                    self._pull_all_quotes()
                    break
                self.last_seq = ev.seq

            if self.latency.delay_steps > 0:
                for action in self.latency.pop_ready(step):
                    self._execute_queued(action.kind, action.order_id)

            self._apply_event(ev, step)

            bb, bs, ba, as_ = self._hist_bbo()
            self.current_mark = compute_mark(bb, ba, self.last_trade, self.current_mark)

            time_s = (ev.ts_ns - first_ts) / 1e9
            tau = max(0.0, (last_ts - ev.ts_ns) / 1e9)
            dt_s = max(1e-9, (ev.ts_ns - prev_ts) / 1e9) if step > 0 else 0.001
            prev_ts = ev.ts_ns

            own_fills = tuple(self._pending_fills)
            self._pending_fills.clear()
            new_prints = tuple(self._new_prints)
            self._new_prints.clear()

            own_orders = tuple(
                OwnOrder(
                    order_id=o.order_id,
                    side=o.side,
                    price=o.price,
                    remaining=o.remaining,
                    state=o.state,
                )
                for o in self.registry.live_orders(self.agent.agent_id)
            )
            view = BookView(
                step=step,
                time_s=time_s,
                tau=tau,
                best_bid=bb,
                best_ask=ba,
                bid_size=bs,
                ask_size=as_,
                last_trade=self.last_trade,
                recent_prints=tuple(self._recent_prints),
                new_prints=new_prints,
                own_open_orders=own_orders,
                own_fills=own_fills,
                inventory=self.account.inventory,
                cash_ticks=self.account.cash_ticks,
            )

            td0 = time.perf_counter_ns()
            intents = self.agent.on_event(view, own_fills, step)
            td1 = time.perf_counter_ns()
            self.metrics.record_decision_ns(td1 - td0)

            self._process_intents(intents, step, bb, ba)

            for oid in self.risk_gate.breach_cancels(
                self.agent.agent_id, self.registry, self.account, self.current_mark
            ):
                self._cancel_now(oid)

            self.metrics.record_step(
                step=step,
                dt_s=dt_s,
                account=self.account,
                best_bid=bb,
                best_ask=ba,
                last_trade=self.last_trade,
            )
            self.processed_events += 1

        wall = time.perf_counter() - t0
        return self._build_report(wall)

    def _apply_event(self, ev: ReplayEvent, step: int) -> None:
        if ev.event_type == "L1":
            self._l1_bid = (ev.bid_price_ticks, ev.bid_size)
            self._l1_ask = (ev.ask_price_ticks, ev.ask_size)
        elif ev.event_type == "L2":
            self._has_l2 = True
            if ev.side is None or ev.price_ticks is None or ev.size is None:
                raise ValueError("L2 event requires side, price, and size")
            book = self.hist_bids if ev.side is Side.BUY else self.hist_asks
            if ev.size <= 0:
                book.pop(ev.price_ticks, None)
                new_sz = 0
            else:
                book[ev.price_ticks] = ev.size
                new_sz = ev.size
            for oid in self.own_lob.ids_at(ev.side, ev.price_ticks):
                if oid in self._queue_ahead:
                    self._queue_ahead[oid] = min(self._queue_ahead[oid], new_sz)
        elif ev.event_type == "TRADE":
            if ev.price_ticks is None or ev.size is None or ev.aggressor_side is None:
                raise ValueError("TRADE event requires price, size, and aggressor_side")
            self.last_trade = ev.price_ticks
            pub = PublicPrint(
                print_id=self._next_print_id,
                price=ev.price_ticks,
                size=ev.size,
                aggressor_side=ev.aggressor_side,
                step=step,
            )
            self._next_print_id += 1
            self._recent_prints.append(pub)
            self._new_prints.append(pub)
            self._match_passive_on_trade(
                trade_price=ev.price_ticks,
                trade_size=ev.size,
                aggressor_side=ev.aggressor_side,
                step=step,
            )

    def _match_passive_on_trade(
        self,
        trade_price: int,
        trade_size: int,
        aggressor_side: Side,
        step: int,
    ) -> None:
        remaining_print = trade_size
        if remaining_print <= 0:
            return

        if aggressor_side is Side.SELL:
            # Market sell hits resting BUY orders with price >= trade_price.
            while (
                remaining_print > 0
                and self.own_lob.best_bid is not None
                and self.own_lob.best_bid >= trade_price
            ):
                px = self.own_lob.best_bid
                oid = self.own_lob.peek(Side.BUY, px)
                if oid is None:
                    break
                order = self.registry.get(oid)
                if order.remaining <= 0 or order.state not in BOOK_STATES:
                    self.own_lob.pop_front(Side.BUY, px)
                    continue
                remaining_print = self._fill_resting(order, px, trade_price, remaining_print, step)
                if order.remaining == 0:
                    self.own_lob.pop_front(Side.BUY, px)
                else:
                    break
        else:
            # Market buy lifts resting SELL orders with price <= trade_price.
            while (
                remaining_print > 0
                and self.own_lob.best_ask is not None
                and self.own_lob.best_ask <= trade_price
            ):
                px = self.own_lob.best_ask
                oid = self.own_lob.peek(Side.SELL, px)
                if oid is None:
                    break
                order = self.registry.get(oid)
                if order.remaining <= 0 or order.state not in BOOK_STATES:
                    self.own_lob.pop_front(Side.SELL, px)
                    continue
                remaining_print = self._fill_resting(order, px, trade_price, remaining_print, step)
                if order.remaining == 0:
                    self.own_lob.pop_front(Side.SELL, px)
                else:
                    break

    def _fill_resting(
        self,
        order: Order,
        order_price: int,
        trade_price: int,
        remaining_print: int,
        step: int,
    ) -> int:
        if order_price == trade_price:
            ahead = self._queue_ahead.get(order.order_id, 0)
            consumed_ahead = min(remaining_print, ahead)
            self._queue_ahead[order.order_id] = ahead - consumed_ahead
            leftover = remaining_print - consumed_ahead
        else:
            leftover = remaining_print

        if leftover <= 0:
            return 0

        fillable_cap = int(math.floor(leftover * self.queue_haircut))
        fill_qty = min(order.remaining, fillable_cap)
        if fill_qty <= 0:
            return leftover

        self.registry.fill(order.order_id, fill_qty)
        if order.side is Side.BUY:
            self.account.cash_ticks -= order_price * fill_qty
            self.account.inventory += fill_qty
        else:
            self.account.cash_ticks += order_price * fill_qty
            self.account.inventory -= fill_qty

        bb, _, ba, _ = self._hist_bbo()
        mark = compute_mark(bb, ba, self.last_trade, self.current_mark)
        fill = Fill(
            order_id=order.order_id,
            agent_id=self.agent.agent_id,
            side=order.side,
            price=order_price,
            qty=fill_qty,
            aggressor=False,
            step=step,
        )
        self._pending_fills.append(fill)
        self.metrics.on_fill(fill, self.account, mark)
        return leftover - fill_qty

    def _process_intents(
        self,
        intents: list[OrderIntent],
        step: int,
        best_bid: int | None,
        best_ask: int | None,
    ) -> None:
        for intent in intents:
            if intent.action == "cancel" and intent.order_id is not None:
                order = self.registry.get(intent.order_id)
                if order.state not in LIVE_STATES:
                    continue
                if self.latency.delay_steps == 0:
                    self._cancel_now(order.order_id)
                else:
                    self.latency.enqueue_cancel(order.order_id, step)
            elif (
                intent.action == "place"
                and intent.side is not None
                and intent.price is not None
                and intent.qty is not None
                and intent.qty >= 1
            ):
                order = self.registry.create(
                    agent_id=self.agent.agent_id,
                    side=intent.side,
                    price=intent.price,
                    qty=intent.qty,
                    created_step=step,
                )
                self.metrics.record_submission(intent.qty)
                decision = self.risk_gate.check_submit(
                    order=order,
                    registry=self.registry,
                    account=self.account,
                    best_bid=best_bid,
                    best_ask=best_ask,
                    mark_ticks=self.current_mark,
                )
                if not decision.approved:
                    self.registry.reject_new(order.order_id)
                    continue
                if decision.clipped_qty < order.remaining:
                    self.registry.clip(order.order_id, decision.clipped_qty)
                if self.latency.delay_steps == 0:
                    self.registry.to_open_from_new(order.order_id)
                    self.own_lob.add(order.side, order.price, order.order_id)
                    self._queue_ahead[order.order_id] = self._hist_size_at(
                        order.side, order.price
                    )
                else:
                    self.registry.to_pending(order.order_id)
                    self.latency.enqueue_activate(order.order_id, step)

    def _execute_queued(self, kind: str, order_id: int) -> None:
        if kind == "cancel":
            self._cancel_now(order_id)
        elif kind == "activate":
            order = self.registry.get(order_id)
            if order.state is not OrderState.PENDING:
                return
            bb, _, ba, _ = self._hist_bbo()
            decision = self.risk_gate.check_activate(
                order=order,
                registry=self.registry,
                account=self.account,
                best_bid=bb,
                best_ask=ba,
                mark_ticks=self.current_mark,
            )
            if not decision.approved:
                self.registry.reject_pending(order_id)
                return
            if decision.clipped_qty < order.remaining:
                self.registry.clip(order_id, decision.clipped_qty)
            self.registry.to_open_from_pending(order_id)
            self.own_lob.add(order.side, order.price, order_id)
            self._queue_ahead[order_id] = self._hist_size_at(order.side, order.price)

    def _cancel_now(self, order_id: int) -> bool:
        order = self.registry.get(order_id)
        was_on_book = order.state in BOOK_STATES
        if not self.registry.try_cancel(order_id):
            return False
        if was_on_book:
            self.own_lob.remove(order.side, order.price, order_id)
        self._queue_ahead.pop(order_id, None)
        return True

    def _pull_all_quotes(self) -> None:
        for order in self.registry.live_orders(self.agent.agent_id):
            self._cancel_now(order.order_id)

    def _build_report(self, wall_seconds: float) -> dict[str, object]:
        return {
            "mode": "replay",
            "stream_valid": self.stream_valid,
            "stop_reason": self.stop_reason,
            "processed_events": self.processed_events,
            "delay_steps": self.delay_steps,
            "model_assumptions": {
                "queue_position": "behind_displayed_size",
                "queue_haircut": self.queue_haircut,
                "passive_only": True,
                "tick_value": self.tick_value,
                "sharpe_is_per_step": True,
            },
            "mm": self.metrics.summary(
                total_events=self.processed_events, wall_seconds=wall_seconds
            ),
        }
