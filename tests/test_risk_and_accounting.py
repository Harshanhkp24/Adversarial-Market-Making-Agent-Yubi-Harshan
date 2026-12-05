"""Tests for RiskGate open-order reservation, delayed re-check, and accounting identity."""

from __future__ import annotations

from mm.engine import MatchingEngine
from mm.metrics import LedgerMetrics, compute_mark
from mm.risk import RiskConfig, RiskGate
from mm.types import Account, BookView, Fill, OrderIntent, OrderState, Side


class ScriptedAgent:
    def __init__(self, agent_id: str, script: dict[int, list[OrderIntent]]) -> None:
        self.agent_id = agent_id
        self.script = script

    def on_event(
        self, book_view: BookView, own_fills: tuple[Fill, ...], t: int
    ) -> list[OrderIntent]:
        del book_view, own_fills
        return self.script.get(t, [])


def test_inventory_plus_resting_never_exceeds_q_max() -> None:
    q_max = 10
    mm = ScriptedAgent(
        "mm",
        {
            0: [
                OrderIntent.place(Side.BUY, 99, 6),
                OrderIntent.place(Side.BUY, 98, 7),  # should be clipped to 4
                OrderIntent.place(Side.BUY, 97, 5),  # should be rejected (0 capacity)
            ]
        },
    )
    seller = ScriptedAgent("seller", {1: [OrderIntent.place(Side.SELL, 98, 10)]})
    engine = MatchingEngine(
        agents=[mm, seller],
        risk_gates={"mm": RiskGate(RiskConfig(q_max=q_max, passive_only=True))},
        delay_steps=0,
        horizon_steps=3,
    )

    engine.step(0)
    o1 = engine.registry.get(1)
    o2 = engine.registry.get(2)
    o3 = engine.registry.get(3)
    assert o1.remaining == 6
    assert o2.remaining == 4
    assert o3.state is OrderState.REJECTED

    engine.step(1)
    assert abs(engine.accounts["mm"].inventory) <= q_max
    assert engine.accounts["mm"].inventory == 10
    resting_bid = sum(
        o.remaining for o in engine.registry.live_orders("mm") if o.side is Side.BUY
    )
    assert engine.accounts["mm"].inventory + resting_bid <= q_max


def test_gate_recheck_after_delayed_activation() -> None:
    mm = ScriptedAgent("mm", {0: [OrderIntent.place(Side.BUY, 99, 6)]})
    gate = RiskGate(RiskConfig(q_max=10, passive_only=True))
    engine = MatchingEngine(
        agents=[mm],
        risk_gates={"mm": gate},
        delay_steps=2,
        horizon_steps=4,
    )
    engine.step(0)
    o1 = engine.registry.get(1)
    assert o1.state is OrderState.PENDING

    engine.step(1)
    assert o1.state is OrderState.PENDING

    # Before step 2 activation, simulate inventory rising to +7.
    # At activation (top of step 2), check_activate re-checks capacity (10 - 7 = 3) and clips o1!
    engine.last_trade = 99
    engine.accounts["mm"].cash_ticks = -7 * 99
    engine.accounts["mm"].inventory = 7
    engine.step(2)
    assert o1.state is OrderState.OPEN
    assert o1.remaining == 3


def test_gate_recheck_rejects_pending_when_zero_capacity_or_crossing() -> None:
    # ask_poster places SELL 99 at step 0 (activates at step 2).
    # mm places BUY 100 at step 1 (activates at step 3, when ask 99 is already on book!).
    mm = ScriptedAgent("mm", {1: [OrderIntent.place(Side.BUY, 100, 5)]})
    ask_poster = ScriptedAgent("ap", {0: [OrderIntent.place(Side.SELL, 99, 2)]})
    engine = MatchingEngine(
        agents=[mm, ask_poster],
        risk_gates={"mm": RiskGate(RiskConfig(q_max=10, passive_only=True))},
        delay_steps=2,
        horizon_steps=5,
    )
    engine.step(0)
    engine.step(1)
    assert engine.registry.get(2).state is OrderState.PENDING
    engine.step(2)
    assert engine.lob.best_ask == 99
    # Ask at 99 is now in book at step 3 when mm's BUY at 100 tries to activate -> passive_only rejects!
    engine.step(3)
    assert engine.registry.get(2).state is OrderState.REJECTED
    assert engine.lob.best_bid is None


def test_accounting_identity_on_empty_one_sided_and_crossed_books() -> None:
    metrics = LedgerMetrics("mm", tick_value=0.01)
    acct = Account(cash_ticks=0, inventory=0)

    # Empty book, no last trade.
    m0 = metrics.record_step(0, 0.1, acct, best_bid=None, best_ask=None, last_trade=None)
    assert m0 is None

    # One-sided book with last trade -> falls back to last_trade.
    acct.cash_ticks = -500
    acct.inventory = 5
    m1 = metrics.record_step(1, 0.1, acct, best_bid=99, best_ask=None, last_trade=100)
    assert m1 == 100.0

    # Crossed book (best_bid >= best_ask) -> does NOT produce mid; uses last_trade / previous_mark.
    assert compute_mark(best_bid=102, best_ask=101, last_trade=None, previous_mark=100.0) == 100.0
    m2 = metrics.record_step(2, 0.1, acct, best_bid=102, best_ask=101, last_trade=101)
    assert m2 == 101.0

    # Empty book later -> retains previous_mark.
    m3 = metrics.record_step(3, 0.1, acct, best_bid=None, best_ask=None, last_trade=None)
    assert m3 == 101.0
    assert metrics.max_accounting_error <= 1e-11
