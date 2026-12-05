"""Tests for latency semantics and deterministic seed/observer invariance."""

from __future__ import annotations

from mm.engine import MatchingEngine
from mm.scenarios import run_scenario
from mm.types import BookView, Fill, OrderIntent, OrderState, Side


class ScriptedAgent:
    def __init__(self, agent_id: str, script: dict[int, list[OrderIntent]]) -> None:
        self.agent_id = agent_id
        self.script = script

    def on_event(
        self, book_view: BookView, own_fills: tuple[Fill, ...], t: int
    ) -> list[OrderIntent]:
        del book_view, own_fills
        return self.script.get(t, [])


class PassiveObserver:
    def __init__(self, agent_id: str = "observer") -> None:
        self.agent_id = agent_id
        self.seen_steps: list[int] = []

    def on_event(
        self, book_view: BookView, own_fills: tuple[Fill, ...], t: int
    ) -> list[OrderIntent]:
        del own_fills
        self.seen_steps.append(book_view.step)
        return []


def test_latency_order_cannot_fill_before_activation() -> None:
    mm = ScriptedAgent("mm", {0: [OrderIntent.place(Side.BUY, 100, 4)]})
    # Taker tries to sell at step 1, BEFORE mm's order activates at step 2.
    taker = ScriptedAgent("taker", {1: [OrderIntent.place(Side.SELL, 100, 4)]})
    engine = MatchingEngine(agents=[mm, taker], delay_steps=2, horizon_steps=4)

    engine.step(0)
    assert engine.registry.get(1).state is OrderState.PENDING
    assert engine.lob.best_bid is None

    engine.step(1)
    # MM order was still PENDING, so taker could NOT fill against it.
    assert engine.registry.get(1).state is OrderState.PENDING
    assert engine.registry.get(1).filled == 0

    engine.step(2)
    assert engine.registry.get(1).state is OrderState.OPEN
    assert engine.lob.best_bid == 100


def test_latency_cancel_pending_prevents_opening() -> None:
    mm = ScriptedAgent(
        "mm",
        {
            0: [OrderIntent.place(Side.BUY, 100, 4)],
            1: [OrderIntent.cancel(1)],
        },
    )
    # Submit delay=2 -> activates at step 2; cancel sent at step 1 with delay=2 -> activates step 3.
    # To test cancel of PENDING removing before opening, set submit at step 0, cancel via immediate
    # or test direct LatencyQueue where cancel matures <= activate:
    engine = MatchingEngine(agents=[mm], delay_steps=3, horizon_steps=5)
    engine.step(0)
    assert engine.registry.get(1).state is OrderState.PENDING
    # Enqueue cancel to mature at step 2 (before activation at step 3).
    engine.latency.enqueue_cancel(1, current_step=-1)  # delivers at step 2
    engine.step(1)
    engine.step(2)
    assert engine.registry.get(1).state is OrderState.CANCELED
    engine.step(3)
    # Never opens!
    assert engine.registry.get(1).state is OrderState.CANCELED
    assert engine.lob.best_bid is None


def test_latency_cancel_in_flight_can_still_fill() -> None:
    # delay_steps=2:
    # Step 0: mm places BUY 100 (activates at step 2).
    # Step 1: taker places SELL 100 (activates at step 3).
    # Step 2: mm BUY opens; mm sends cancel(1) (matures at step 4).
    # Step 3: taker SELL activates and fills mm's BUY while cancel is still in flight!
    mm = ScriptedAgent(
        "mm",
        {
            0: [OrderIntent.place(Side.BUY, 100, 4)],
            2: [OrderIntent.cancel(1)],
        },
    )
    taker = ScriptedAgent("taker", {1: [OrderIntent.place(Side.SELL, 100, 4)]})
    engine = MatchingEngine(agents=[mm, taker], delay_steps=2, horizon_steps=5)

    engine.step(0)
    engine.step(1)
    engine.step(2)
    assert engine.registry.get(1).state is OrderState.OPEN
    engine.step(3)
    assert engine.registry.get(1).state is OrderState.FILLED
    assert engine.accounts["mm"].inventory == 4

    engine.step(4)
    # Delayed cancel of already-FILLED order is a safe no-op.
    assert engine.registry.get(1).state is OrderState.FILLED


def test_same_seed_determinism_and_observer_invariance() -> None:
    r1 = run_scenario("jump", seed=777, n_steps=400)
    r2 = run_scenario("jump", seed=777, n_steps=400)

    # Exclude wall-clock timing fields when comparing exact state equality.
    for key in (
        "terminal_pnl",
        "terminal_pnl_ticks",
        "per_step_sharpe",
        "max_drawdown",
        "time_weighted_abs_inventory",
        "terminal_inventory",
        "fill_ratio",
        "submitted_qty",
        "filled_qty",
        "fill_count",
        "markout_ticks",
    ):
        assert r1["mm"][key] == r2["mm"][key]
        assert r1["baseline_naive_mm"][key] == r2["baseline_naive_mm"][key]

    # Adding a passive observer must not alter fills, cash, or inventory.
    a = ScriptedAgent("a", {0: [OrderIntent.place(Side.BUY, 100, 5)]})
    b = ScriptedAgent("b", {1: [OrderIntent.place(Side.SELL, 100, 3)]})
    e_base = MatchingEngine(agents=[a, b], delay_steps=0, horizon_steps=3)
    e_obs = MatchingEngine(
        agents=[a, PassiveObserver("obs"), b], delay_steps=0, horizon_steps=3
    )
    e_base.run(3)
    e_obs.run(3)
    assert e_base.accounts["a"] == e_obs.accounts["a"]
    assert e_base.accounts["b"] == e_obs.accounts["b"]
