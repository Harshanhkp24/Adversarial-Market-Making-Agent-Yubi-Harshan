"""Tests for OrderRegistry state machine, PriceTimeLOB FIFO, and dead-order guards."""

from __future__ import annotations

import pytest

from mm.book import PriceTimeLOB
from mm.engine import MatchingEngine
from mm.registry import OrderRegistry
from mm.types import BookView, Fill, IllegalTransition, OrderIntent, OrderState, Side


class ScriptedAgent:
    def __init__(self, agent_id: str, script: dict[int, list[OrderIntent]]) -> None:
        self.agent_id = agent_id
        self.script = script

    def on_event(
        self, book_view: BookView, own_fills: tuple[Fill, ...], t: int
    ) -> list[OrderIntent]:
        del book_view, own_fills
        return self.script.get(t, [])


def test_illegal_transitions_and_no_double_fill() -> None:
    reg = OrderRegistry()
    o1 = reg.create("a", Side.BUY, 100, 5, created_step=0)
    assert o1.state is OrderState.NEW
    with pytest.raises(IllegalTransition):
        reg.fill(o1.order_id, 1)
    with pytest.raises(IllegalTransition):
        reg.to_open_from_pending(o1.order_id)

    reg.to_open_from_new(o1.order_id)
    assert o1.state is OrderState.OPEN

    with pytest.raises(IllegalTransition):
        reg.fill(o1.order_id, 6)
    with pytest.raises(IllegalTransition):
        reg.clip(o1.order_id, 3)

    reg.fill(o1.order_id, 5)
    assert o1.state is OrderState.FILLED
    assert o1.remaining == 0

    with pytest.raises(IllegalTransition):
        reg.fill(o1.order_id, 1)
    with pytest.raises(IllegalTransition):
        reg.cancel(o1.order_id)
    assert reg.try_cancel(o1.order_id) is False

    o2 = reg.create("a", Side.SELL, 102, 4, created_step=0)
    reg.to_open_from_new(o2.order_id)
    assert reg.try_cancel(o2.order_id) is True
    assert o2.state is OrderState.CANCELED
    assert reg.try_cancel(o2.order_id) is False
    with pytest.raises(IllegalTransition):
        reg.fill(o2.order_id, 1)
    with pytest.raises(IllegalTransition):
        reg.cancel(o2.order_id)


def test_fifo_across_two_orders_same_tick_and_partial_cancel() -> None:
    a1 = ScriptedAgent("a1", {0: [OrderIntent.place(Side.BUY, 100, 4)]})
    a2 = ScriptedAgent("a2", {0: [OrderIntent.place(Side.BUY, 100, 4)]})
    taker = ScriptedAgent("taker", {1: [OrderIntent.place(Side.SELL, 100, 6)]})
    engine = MatchingEngine(agents=[a1, a2, taker], delay_steps=0, horizon_steps=3)

    engine.step(0)
    assert engine.lob.ids_at(Side.BUY, 100) == (1, 2)

    engine.step(1)
    o1 = engine.registry.get(1)
    o2 = engine.registry.get(2)
    assert o1.state is OrderState.FILLED
    assert o1.filled == 4
    assert o1.remaining == 0

    assert o2.state is OrderState.PARTIALLY_FILLED
    assert o2.filled == 2
    assert o2.remaining == 2

    # Cancel remaining 2 on PARTIALLY_FILLED: filled 2 stays filled.
    assert engine._cancel_now(2) is True
    assert o2.state is OrderState.CANCELED
    assert o2.filled == 2
    assert o2.remaining == 0
    assert engine.lob.best_bid is None


def test_book_refuses_dead_or_zero_remaining_id() -> None:
    a1 = ScriptedAgent("a1", {0: [OrderIntent.place(Side.BUY, 100, 2)]})
    a2 = ScriptedAgent("a2", {0: [OrderIntent.place(Side.BUY, 100, 3)]})
    taker = ScriptedAgent("taker", {1: [OrderIntent.place(Side.SELL, 100, 3)]})
    engine = MatchingEngine(agents=[a1, a2, taker], delay_steps=0, horizon_steps=3)

    engine.step(0)
    # Manually mark order 1 CANCELED in registry while leaving its id in LOB.
    engine.registry.cancel(1)
    engine.step(1)

    o1 = engine.registry.get(1)
    o2 = engine.registry.get(2)
    assert o1.filled == 0
    assert o1.state is OrderState.CANCELED
    assert o2.filled == 3
    assert o2.state is OrderState.FILLED


def test_lob_best_bid_ask_updates() -> None:
    lob = PriceTimeLOB()
    assert lob.best_bid is None and lob.best_ask is None
    lob.add(Side.BUY, 99, 1)
    lob.add(Side.BUY, 100, 2)
    lob.add(Side.SELL, 102, 3)
    lob.add(Side.SELL, 101, 4)
    assert lob.best_bid == 100
    assert lob.best_ask == 101
    lob.pop_front(Side.BUY, 100)
    assert lob.best_bid == 99
    lob.remove(Side.SELL, 101, 4)
    assert lob.best_ask == 102
