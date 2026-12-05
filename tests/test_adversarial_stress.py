"""Adversarial stress tests: one-sided toxic dumps never breach Q_max."""

from __future__ import annotations

import numpy as np
import pytest

from mm.adversaries import DumpFlowAgent, InformedFlowAgent, LatentMarketState, UninformedFlowAgent
from mm.engine import MatchingEngine
from mm.risk import RiskConfig, RiskGate
from mm.scenarios import run_scenario
from mm.strategy import ASConfig, ASQuoter
from mm.types import Side


@pytest.mark.parametrize("delay_steps", [0, 2])
def test_one_sided_informed_and_dump_flow_never_breaches_q_max(delay_steps: int) -> None:
    q_max = 12
    rng = np.random.default_rng(999)
    latent = LatentMarketState(
        fair_value=1000.0,
        drift=-0.5,
        step_vol=0.4,
        drift_ar=0.95,
        drift_shock_std=0.1,
    )
    mm = ASQuoter(agent_id="mm", config=ASConfig(q_max=q_max))
    seed_liq = UninformedFlowAgent("uninformed", rng=rng, arrival_rate=1.0, passive_prob=0.0)
    informed = InformedFlowAgent("informed", latent=latent, rng=rng, arrival_prob=1.0, max_qty=5)
    dump = DumpFlowAgent(
        "dump", rng=rng, burst_prob=0.5, burst_len=20, burst_qty=5, fixed_side=Side.SELL
    )

    engine = MatchingEngine(
        agents=[mm, seed_liq, informed, dump],
        risk_gates={"mm": RiskGate(RiskConfig(q_max=q_max, passive_only=True))},
        delay_steps=delay_steps,
        horizon_steps=300,
        step_hook=lambda t: latent.step(t, rng),
    )
    for t in range(300):
        engine.step(t)
        assert abs(engine.accounts["mm"].inventory) <= q_max

    assert engine.primary_metrics.max_accounting_error <= 1e-11


@pytest.mark.parametrize("regime", ["calm", "jump", "toxic"])
def test_default_regimes_respect_risk_and_accounting(regime: str) -> None:
    report = run_scenario(regime, n_steps=300)
    mm_metrics = report["mm"]
    assert abs(mm_metrics["terminal_inventory"]) <= 20  # type: ignore[index]
    assert mm_metrics["max_accounting_error"] <= 1e-11  # type: ignore[index]
