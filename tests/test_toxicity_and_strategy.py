"""Tests for causal ToxicityOFI (no lookahead) and ASQuoter edge cases."""

from __future__ import annotations

import math

from mm.strategy import ASConfig, ASQuoter, compute_microprice
from mm.toxicity import MarkedHawkes, ToxicityConfig, ToxicityOFI
from mm.types import BookView, Fill, PublicPrint, Side


def _view(
    step: int,
    best_bid: int | None,
    best_ask: int | None,
    last_trade: int | None = None,
    tau: float = 10.0,
    inventory: int = 0,
    new_prints: tuple[PublicPrint, ...] = (),
) -> BookView:
    return BookView(
        step=step,
        time_s=step * 0.1,
        tau=tau,
        best_bid=best_bid,
        best_ask=best_ask,
        bid_size=5 if best_bid is not None else None,
        ask_size=5 if best_ask is not None else None,
        last_trade=last_trade,
        recent_prints=new_prints,
        new_prints=new_prints,
        own_open_orders=(),
        own_fills=(),
        inventory=inventory,
        cash_ticks=0,
    )


def test_toxicity_unchanged_when_future_mids_altered() -> None:
    cfg = ToxicityConfig(markout_horizon_steps=5)
    t_orig = ToxicityOFI(cfg)
    t_alt = ToxicityOFI(cfg)

    fill0 = Fill(order_id=1, agent_id="mm", side=Side.BUY, price=100, qty=2, aggressor=False, step=0)
    # Run identical history through step 4 (before horizon 5 completes).
    snaps_orig = []
    snaps_alt = []
    for step in range(5):
        fills = (fill0,) if step == 0 else ()
        v = _view(step, best_bid=99, best_ask=101, last_trade=100)
        snaps_orig.append(t_orig.update(v, fills, 100.0))
        snaps_alt.append(t_alt.update(v, fills, 100.0))

    assert snaps_orig == snaps_alt

    # At step 5, alter the future mid ONLY in t_alt (crash to 90 vs stay 100).
    snap5_orig = t_orig.update(_view(5, 99, 101, 100), (), 100.0)
    snap5_alt = t_alt.update(_view(5, 89, 91, 90), (), 90.0)

    # Prior snapshots (t <= 4) were unaffected by future mid; step 5 reflects completed markout.
    assert snaps_orig[-1] == snaps_alt[-1]
    assert snap5_alt.toxicity > snap5_orig.toxicity


def test_as_quoter_empty_one_sided_and_tau_zero_spread_floor() -> None:
    quoter = ASQuoter(config=ASConfig(q_max=10, min_half_spread_ticks=1))

    # Empty book and no last trade -> no quote.
    assert quoter.on_event(_view(0, None, None, None), (), 0) == []

    # One-sided book with last_trade -> quotes around last_trade with bid < ask.
    intents = quoter.on_event(_view(1, 99, None, last_trade=100), (), 1)
    buys = [i for i in intents if i.action == "place" and i.side is Side.BUY]
    sells = [i for i in intents if i.action == "place" and i.side is Side.SELL]
    assert len(buys) == 1 and len(sells) == 1
    assert buys[0].price is not None and sells[0].price is not None
    assert buys[0].price < sells[0].price

    # Calm book at tau = 0.0 -> min_half_spread_ticks floor keeps bid < ask.
    intents_end = quoter.on_event(_view(2, 99, 101, last_trade=100, tau=0.0), (), 2)
    b2 = [i for i in intents_end if i.action == "place" and i.side is Side.BUY][0]
    s2 = [i for i in intents_end if i.action == "place" and i.side is Side.SELL][0]
    assert b2.price is not None and s2.price is not None
    assert s2.price - b2.price >= 2


def test_as_quoter_throttles_risk_increasing_side_to_zero() -> None:
    quoter = ASQuoter(config=ASConfig(q_max=10, base_qty=4))
    low_inv = quoter.on_event(_view(0, 99, 101, 100, inventory=0), (), 0)
    mid_inv = quoter.on_event(_view(1, 99, 101, 100, inventory=5), (), 1)
    at_limit = quoter.on_event(_view(2, 99, 101, 100, inventory=10), (), 2)

    low_buy = [i for i in low_inv if i.side is Side.BUY][0].qty
    mid_buy = [i for i in mid_inv if i.side is Side.BUY][0].qty
    limit_buys = [i for i in at_limit if i.action == "place" and i.side is Side.BUY]
    assert low_buy is not None and mid_buy is not None
    assert 0 < mid_buy < low_buy
    assert limit_buys == []


def test_microprice_shifts_with_imbalance_and_damps_with_spread() -> None:
    # 1-tick spread (100 / 101): Stoikov microprice shifts toward ask when V_bid > V_ask.
    tight_bid_heavy = compute_microprice(100, 101, bid_size=9, ask_size=1)
    tight_balanced = compute_microprice(100, 101, bid_size=5, ask_size=5)
    tight_ask_heavy = compute_microprice(100, 101, bid_size=1, ask_size=9)
    assert tight_balanced == 100.5
    assert math.isclose(tight_bid_heavy, 100.9, rel_tol=1e-9)
    assert math.isclose(tight_ask_heavy, 100.1, rel_tol=1e-9)

    # Wider spread (95 / 105, mid=100): imbalance offset from mid is damped relative to half-spread.
    wide_bid_heavy = compute_microprice(95, 105, bid_size=9, ask_size=1)
    assert 100.0 < wide_bid_heavy < 101.0


def test_marked_hawkes_o1_decay_and_log_volume_excitation() -> None:
    h = MarkedHawkes(mu=0.5, beta=2.0, alpha0=0.4, kappa=0.5)
    h.record_trade(Side.BUY, volume=9, time_s=1.0)
    expected_r = 0.4 + 0.5 * math.log1p(9)
    assert math.isclose(h.r_buy, expected_r, rel_tol=1e-9)
    assert math.isclose(h.lambda_buy, 0.5 + expected_r, rel_tol=1e-9)

    # Decay over dt = 0.5s with beta = 2.0 -> factor exp(-1.0)
    h.advance(1.5)
    assert math.isclose(h.r_buy, expected_r * math.exp(-1.0), rel_tol=1e-9)
    assert h.r_sell == 0.0


def test_sign_conventions_inventory_and_hawkes_do_not_chase_sweeps() -> None:
    quoter_long = ASQuoter(config=ASConfig(q_max=20))
    quoter_long.on_event(_view(0, 999, 1001, 1000, inventory=10), (), 0)
    assert quoter_long.last_reservation is not None
    assert quoter_long.last_microprice is not None
    assert quoter_long.last_reservation < quoter_long.last_microprice

    quoter_short = ASQuoter(config=ASConfig(q_max=20))
    quoter_short.on_event(_view(0, 999, 1001, 1000, inventory=-10), (), 0)
    assert quoter_short.last_reservation is not None
    assert quoter_short.last_microprice is not None
    assert quoter_short.last_reservation > quoter_short.last_microprice

    # Toxic BUY sweep at q=0: ask backs away upward, bid does NOT chase above P_micro.
    quoter_sweep = ASQuoter(config=ASConfig(q_max=20))
    buy_prints = tuple(
        PublicPrint(print_id=i + 1, price=1001, size=5, aggressor_side=Side.BUY, step=1)
        for i in range(4)
    )
    intents = quoter_sweep.on_event(
        _view(1, 999, 1001, 1001, inventory=0, new_prints=buy_prints), (), 1
    )
    bid = [i for i in intents if i.action == "place" and i.side is Side.BUY][0]
    ask = [i for i in intents if i.action == "place" and i.side is Side.SELL][0]
    assert bid.price is not None and ask.price is not None
    assert ask.price >= 1002
    assert bid.price < 1000


def test_vpin_widens_optimal_spread() -> None:
    calm_q = ASQuoter(config=ASConfig(q_max=20))
    calm_q.on_event(_view(0, 999, 1001, 1000), (), 0)
    calm_delta = calm_q.last_spread_delta

    tox_q = ASQuoter(config=ASConfig(q_max=20))
    sell_prints = tuple(
        PublicPrint(print_id=i + 1, price=999, size=6, aggressor_side=Side.SELL, step=1)
        for i in range(4)
    )
    tox_q.on_event(_view(1, 999, 1001, 999, new_prints=sell_prints), (), 1)
    tox_delta = tox_q.last_spread_delta

    assert calm_delta is not None and tox_delta is not None
    assert tox_delta > calm_delta
