"""Seeded synthetic scenarios: calm, jump, and toxic regimes."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from mm.adversaries import (
    DumpFlowAgent,
    HerdingFlowAgent,
    InformedFlowAgent,
    LatentMarketState,
    NaiveMM,
    UninformedFlowAgent,
)
from mm.engine import MatchingEngine
from mm.risk import RiskConfig, RiskGate
from mm.strategy import ASConfig, ASQuoter
from mm.toxicity import ToxicityConfig

DEFAULT_SEEDS: dict[str, int] = {
    "calm": 101,
    "jump": 202,
    "toxic": 303,
}


@dataclass(frozen=True)
class ScenarioSpec:
    name: str
    default_seed: int
    n_steps: int = 1500
    dt: float = 0.01
    tick_value: float = 0.01
    q_max: int = 20
    step_vol: float = 0.35
    drift_ar: float = 0.80
    drift_shock_std: float = 0.04
    jump_prob: float = 0.0
    jump_scale: float = 0.0
    uninformed_rate: float = 1.6
    uninformed_passive_prob: float = 0.25
    informed_prob: float = 0.25
    informed_edge: float = 1.2
    herding_prob: float = 0.20
    dump_prob: float = 0.005
    dump_len: int = 4


SCENARIOS: dict[str, ScenarioSpec] = {
    "calm": ScenarioSpec(
        name="calm",
        default_seed=101,
        step_vol=0.08,
        drift_ar=0.25,
        drift_shock_std=0.005,
        jump_prob=0.0,
        jump_scale=0.0,
        uninformed_rate=2.4,
        uninformed_passive_prob=0.0,
        informed_prob=0.0,
        informed_edge=2.5,
        herding_prob=0.0,
        dump_prob=0.0,
        dump_len=0,
    ),
    "jump": ScenarioSpec(
        name="jump",
        default_seed=202,
        step_vol=0.40,
        drift_ar=0.82,
        drift_shock_std=0.05,
        jump_prob=0.015,
        jump_scale=9.0,
        uninformed_rate=1.5,
        informed_prob=0.75,
        informed_edge=0.9,
        herding_prob=0.55,
        dump_prob=0.01,
        dump_len=6,
    ),
    "toxic": ScenarioSpec(
        name="toxic",
        default_seed=303,
        step_vol=0.45,
        drift_ar=0.92,
        drift_shock_std=0.12,
        jump_prob=0.01,
        jump_scale=6.0,
        uninformed_rate=1.2,
        informed_prob=0.85,
        informed_edge=0.7,
        herding_prob=0.75,
        dump_prob=0.03,
        dump_len=10,
    ),
}


def _build_scenario_parts(
    name: str,
    seed: int | None = None,
    delay_steps: int = 0,
    n_steps: int | None = None,
    q_max: int | None = None,
) -> tuple[MatchingEngine, ScenarioSpec, int, LatentMarketState, ASQuoter]:
    if name not in SCENARIOS:
        raise ValueError(f"Unknown scenario {name!r}; expected one of {sorted(SCENARIOS)}")
    spec = SCENARIOS[name]
    actual_seed = spec.default_seed if seed is None else seed
    steps = spec.n_steps if n_steps is None else n_steps
    limit = spec.q_max if q_max is None else q_max

    # Single seeded RNG stream consumed in a fixed call order.
    rng = np.random.default_rng(actual_seed)

    latent = LatentMarketState(
        fair_value=1000.0,
        drift=0.0,
        step_vol=spec.step_vol,
        drift_ar=spec.drift_ar,
        drift_shock_std=spec.drift_shock_std,
        jump_prob=spec.jump_prob,
        jump_scale=spec.jump_scale,
    )

    mm = ASQuoter(
        agent_id="mm",
        config=ASConfig(q_max=limit, default_dt_s=spec.dt),
        toxicity_config=ToxicityConfig(),
    )
    naive = NaiveMM(agent_id="naive_mm", half_spread_ticks=1, qty=3, q_max=limit)
    uninformed = UninformedFlowAgent(
        agent_id="uninformed",
        rng=rng,
        initial_price=1000,
        arrival_rate=spec.uninformed_rate,
        passive_prob=spec.uninformed_passive_prob,
    )
    informed = InformedFlowAgent(
        agent_id="informed",
        latent=latent,
        rng=rng,
        edge_ticks=spec.informed_edge,
        arrival_prob=spec.informed_prob,
    )
    herding = HerdingFlowAgent(
        agent_id="herding",
        rng=rng,
        follow_prob=spec.herding_prob,
    )
    dump = DumpFlowAgent(
        agent_id="dump",
        rng=rng,
        burst_prob=spec.dump_prob,
        burst_len=spec.dump_len,
    )

    risk_cfg = RiskConfig(q_max=limit, max_open_orders=8, tick_size=1, passive_only=True)
    # Stable registration order: market maker, baseline, then named adversaries.
    engine = MatchingEngine(
        agents=[mm, naive, uninformed, informed, herding, dump],
        risk_gates={
            "mm": RiskGate(risk_cfg),
            "naive_mm": RiskGate(risk_cfg),
        },
        delay_steps=delay_steps,
        dt=spec.dt,
        horizon_steps=steps,
        tick_value=spec.tick_value,
        primary_agent_id="mm",
        tracked_agent_ids=["mm", "naive_mm"],
        step_hook=lambda t: latent.step(t, rng),
    )
    return engine, spec, actual_seed, latent, mm


def build_scenario_engine(
    name: str,
    seed: int | None = None,
    delay_steps: int = 0,
    n_steps: int | None = None,
    q_max: int | None = None,
) -> tuple[MatchingEngine, ScenarioSpec, int]:
    engine, spec, actual_seed, _, _ = _build_scenario_parts(
        name=name,
        seed=seed,
        delay_steps=delay_steps,
        n_steps=n_steps,
        q_max=q_max,
    )
    return engine, spec, actual_seed


def run_scenario(
    name: str,
    seed: int | None = None,
    delay_steps: int = 0,
    n_steps: int | None = None,
    q_max: int | None = None,
) -> dict[str, object]:
    engine, spec, actual_seed = build_scenario_engine(
        name=name,
        seed=seed,
        delay_steps=delay_steps,
        n_steps=n_steps,
        q_max=q_max,
    )
    metrics = engine.run(n_steps=engine.horizon_steps)
    return {
        "scenario": spec.name,
        "seed": actual_seed,
        "n_steps": engine.horizon_steps,
        "dt_s": spec.dt,
        "tick_value": spec.tick_value,
        "delay_steps": delay_steps,
        "sharpe_definition": "mean_over_std_of_per_step_equity_changes",
        "mm": metrics["mm"],
        "baseline_naive_mm": metrics["naive_mm"],
    }


def run_scenario_with_trace(
    name: str,
    seed: int | None = None,
    delay_steps: int = 0,
    n_steps: int | None = None,
    q_max: int | None = None,
) -> dict[str, object]:
    """Run a synthetic scenario and return both summary metrics and step-by-step UI trace."""
    import time as _time
    from mm.types import Side

    engine, spec, actual_seed, latent, mm = _build_scenario_parts(
        name=name,
        seed=seed,
        delay_steps=delay_steps,
        n_steps=n_steps,
        q_max=q_max,
    )
    trace: list[dict[str, object]] = []
    seen_print_id = 0
    t0 = _time.perf_counter()
    for t in range(engine.horizon_steps):
        engine.step(t)
        mm_live = engine.registry.live_orders("mm")
        naive_live = engine.registry.live_orders("naive_mm")
        mm_bids = [o for o in mm_live if o.side is Side.BUY]
        mm_asks = [o for o in mm_live if o.side is Side.SELL]
        naive_bids = [o for o in naive_live if o.side is Side.BUY]
        naive_asks = [o for o in naive_live if o.side is Side.SELL]

        step_prints: list[list[object]] = []
        for p in engine._recent_prints:
            if p.print_id > seen_print_id:
                seen_print_id = p.print_id
                step_prints.append([p.aggressor_side.value, p.price, p.size])

        mm_eq = engine.primary_metrics.equities_ticks[-1] * spec.tick_value
        naive_eq = engine.metrics["naive_mm"].equities_ticks[-1] * spec.tick_value
        tox = mm.toxicity.snapshot

        trace.append(
            {
                "t": t,
                "time_s": round(t * spec.dt, 4),
                "bb": engine.lob.best_bid,
                "ba": engine.lob.best_ask,
                "last": engine.last_trade,
                "mark": engine.current_mark,
                "fv": round(latent.fair_value, 3),
                "micro": round(mm.last_microprice, 3)
                if mm.last_microprice is not None
                else None,
                "res": round(mm.last_reservation, 3)
                if mm.last_reservation is not None
                else None,
                "delta": round(mm.last_spread_delta, 3)
                if mm.last_spread_delta is not None
                else None,
                "mm_bid": max((o.price for o in mm_bids), default=None),
                "mm_bid_qty": sum(o.remaining for o in mm_bids),
                "mm_ask": min((o.price for o in mm_asks), default=None),
                "mm_ask_qty": sum(o.remaining for o in mm_asks),
                "naive_bid": max((o.price for o in naive_bids), default=None),
                "naive_ask": min((o.price for o in naive_asks), default=None),
                "mm_eq": round(mm_eq, 4),
                "naive_eq": round(naive_eq, 4),
                "mm_inv": engine.accounts["mm"].inventory,
                "naive_inv": engine.accounts["naive_mm"].inventory,
                "tox": round(tox.toxicity, 4),
                "vpin": round(tox.vpin, 4),
                "hawkes_diff": round(tox.lambda_buy - tox.lambda_sell, 4),
                "prints": step_prints,
            }
        )
    engine.wall_seconds += _time.perf_counter() - t0
    metrics = engine.summary()
    return {
        "scenario": spec.name,
        "seed": actual_seed,
        "n_steps": engine.horizon_steps,
        "dt_s": spec.dt,
        "tick_value": spec.tick_value,
        "delay_steps": delay_steps,
        "q_max": engine.risk_gates["mm"].config.q_max,
        "mm": metrics["mm"],
        "baseline_naive_mm": metrics["naive_mm"],
        "trace": trace,
    }


def run_all_scenarios(
    delay_steps: int = 0,
    n_steps: int | None = None,
) -> dict[str, object]:
    results = {
        name: run_scenario(name, delay_steps=delay_steps, n_steps=n_steps)
        for name in ("calm", "jump", "toxic")
    }
    return {
        "mode": "synthetic",
        "model_assumptions": {
            "synthetic_dt_s": 0.01,
            "tick_value": 0.01,
            "sharpe_is_per_step": True,
            "passive_only_mm": True,
        },
        "scenarios": results,
    }
