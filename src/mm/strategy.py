"""Avellaneda-Stoikov quoter with Microprice anchor, O(1) Hawkes skew, and VPIN spread."""

from __future__ import annotations

import math
from dataclasses import dataclass

from mm.toxicity import ToxicityConfig, ToxicityOFI
from mm.types import BookView, Fill, OrderIntent, OwnOrder, Side


def compute_microprice(
    best_bid: int,
    best_ask: int,
    bid_size: int | None,
    ask_size: int | None,
    spread_damp: float = 0.6,
) -> float:
    """Compute spread-damped microprice anchor P_micro = S_t + g(I_t, delta_spread)."""
    mid = 0.5 * (best_bid + best_ask)
    spread = float(best_ask - best_bid)
    if spread <= 0.0:
        return mid
    vb = float(bid_size or 0)
    va = float(ask_size or 0)
    total = vb + va
    if total <= 0.0:
        return mid
    imbalance = vb / total  # I_t = V_bid / (V_bid + V_ask) in [0, 1]
    # Exact Stoikov microprice at 1-tick spread; damped as spread widens.
    weight = 1.0 / (1.0 + spread_damp * max(0.0, spread - 1.0))
    g = (imbalance - 0.5) * min(spread, 2.0) * weight
    return mid + g


@dataclass(frozen=True)
class ASConfig:
    q_max: int = 20
    base_qty: int = 3
    gamma: float = 0.0008
    sigma_floor: float = 1.5
    sigma_init: float = 2.5
    sigma_max: float = 12.0
    kappa_floor: float = 0.4
    kappa_init: float = 2.4
    kappa_max: float = 6.0
    eta_hawkes: float = 0.10
    phi_vpin: float = 7.5
    min_half_spread_ticks: int = 1
    max_half_spread_ticks: int = 10
    tick_size: int = 1
    alpha_vol: float = 0.05
    alpha_intensity: float = 0.12
    default_dt_s: float = 0.01
    microprice_damp: float = 0.6
    skew_floor_ticks: float = 0.35
    skew_power: float = 1.5
    max_open_orders: int = 8


class ASQuoter:
    """Causal AS quoter with Microprice anchor, Marked Hawkes skew, and VPIN spread."""

    def __init__(
        self,
        agent_id: str = "mm",
        config: ASConfig | None = None,
        toxicity_config: ToxicityConfig | None = None,
    ) -> None:
        self.agent_id = agent_id
        self.config = config or ASConfig()
        self.toxicity = ToxicityOFI(toxicity_config)

        self._prev_ref: float | None = None
        self._prev_time_s: float | None = None
        self._ewma_var = self.config.sigma_init ** 2
        self._ewma_arrival_rate = 1.0
        self._cancel_sent_step: dict[int, int] = {}

        # Latest diagnostic values for observability/tests/UI
        self.last_microprice: float | None = None
        self.last_reservation: float | None = None
        self.last_spread_delta: float | None = None

    def on_event(
        self,
        book_view: BookView,
        own_fills: tuple[Fill, ...],
        t: int,
    ) -> list[OrderIntent]:
        cfg = self.config

        # Locked or crossed market: pull working quotes and do not quote inside.
        if (
            book_view.best_bid is not None
            and book_view.best_ask is not None
            and book_view.best_bid >= book_view.best_ask
        ):
            self.toxicity.update(book_view, own_fills, None)
            return self._cancel_all(book_view.own_open_orders, t)

        # Fair-value anchor: P_micro on two-sided uncrossed book, else last trade, else abstain.
        if (
            book_view.best_bid is not None
            and book_view.best_ask is not None
            and book_view.best_bid < book_view.best_ask
        ):
            p_micro = compute_microprice(
                book_view.best_bid,
                book_view.best_ask,
                book_view.bid_size,
                book_view.ask_size,
                spread_damp=cfg.microprice_damp,
            )
        elif book_view.last_trade is not None:
            p_micro = float(book_view.last_trade)
        else:
            self.toxicity.update(book_view, own_fills, None)
            return self._cancel_all(book_view.own_open_orders, t)

        # Online rolling variance sigma^2 and arrival intensity k.
        dt_s = cfg.default_dt_s
        if self._prev_time_s is not None and book_view.time_s > self._prev_time_s:
            dt_s = book_view.time_s - self._prev_time_s

        if self._prev_ref is not None and dt_s > 0.0:
            dm = max(-15.0, min(15.0, p_micro - self._prev_ref))
            inst_var = (dm * dm) / dt_s
            self._ewma_var = (1.0 - cfg.alpha_vol) * self._ewma_var + cfg.alpha_vol * inst_var
            self._ewma_var = min(self._ewma_var, cfg.sigma_max * cfg.sigma_max)

        inst_rate = len(book_view.new_prints) / max(dt_s, 1e-6)
        self._ewma_arrival_rate = (
            (1.0 - cfg.alpha_intensity) * self._ewma_arrival_rate
            + cfg.alpha_intensity * inst_rate
        )
        self._prev_ref = p_micro
        self._prev_time_s = book_view.time_s

        sigma = max(cfg.sigma_floor, min(cfg.sigma_max, math.sqrt(max(0.0, self._ewma_var))))
        k_liq = max(
            cfg.kappa_floor,
            min(cfg.kappa_max, cfg.kappa_init * (0.5 + 0.1 * self._ewma_arrival_rate)),
        )

        tox = self.toxicity.update(book_view, own_fills, p_micro)

        # 1. Optimal spread delta_t = gamma*sigma^2*(T-t) + (2/gamma)*ln(1 + gamma/k) + phi*VPIN_t
        q = book_view.inventory
        q_ratio = min(1.0, abs(q) / cfg.q_max)
        q_signed_ratio = max(-1.0, min(1.0, q / cfg.q_max))
        tau = max(0.0, book_view.tau)

        delta_as = cfg.gamma * (sigma * sigma) * tau + (2.0 / cfg.gamma) * math.log(
            1.0 + cfg.gamma / k_liq
        )
        vpin_penalty = cfg.phi_vpin * tox.toxicity
        delta_t = min(
            2.0 * cfg.max_half_spread_ticks,
            max(2.0 * cfg.min_half_spread_ticks, delta_as + vpin_penalty),
        )
        half_spread = 0.5 * delta_t

        # 2. Reservation price: r_t = P_micro - q*gamma*sigma^2*(T-t) + eta*(lambda_buy - lambda_sell)
        # Bound Hawkes shift below half_spread expansion so quotes back away from toxic sweeps
        # without chasing across P_micro into toxic flow.
        raw_hawkes_skew = cfg.eta_hawkes * (tox.lambda_buy - tox.lambda_sell)
        max_safe_hawkes = max(0.25, 0.45 * half_spread)
        hawkes_skew = max(-max_safe_hawkes, min(max_safe_hawkes, raw_hawkes_skew))

        inv_skew = (
            q * cfg.gamma * (sigma * sigma) * tau
            + cfg.skew_floor_ticks * q_signed_ratio * (1.0 + q_ratio)
        )
        r_t = p_micro - inv_skew + hawkes_skew

        self.last_microprice = p_micro
        self.last_reservation = r_t
        self.last_spread_delta = delta_t

        raw_bid = int(round((r_t - half_spread) / cfg.tick_size)) * cfg.tick_size
        raw_ask = int(round((r_t + half_spread) / cfg.tick_size)) * cfg.tick_size
        if raw_bid >= raw_ask:
            raw_bid = int(math.floor((r_t - cfg.min_half_spread_ticks) / cfg.tick_size)) * cfg.tick_size
            raw_ask = int(math.ceil((r_t + cfg.min_half_spread_ticks) / cfg.tick_size)) * cfg.tick_size
        if raw_bid >= raw_ask:
            raw_ask = raw_bid + cfg.tick_size

        # Passive-only bounds relative to live BBO, plus anti-sweep-chasing guard.
        bid_price = max(cfg.tick_size, raw_bid)
        ask_price = max(bid_price + cfg.tick_size, raw_ask)
        if raw_hawkes_skew > 0.05 and q >= -cfg.base_qty:
            bid_price = min(bid_price, max(cfg.tick_size, int(math.floor(p_micro - cfg.min_half_spread_ticks))))
        if raw_hawkes_skew < -0.05 and q <= cfg.base_qty:
            ask_price = max(ask_price, int(math.ceil(p_micro + cfg.min_half_spread_ticks)))
        if book_view.best_ask is not None and bid_price >= book_view.best_ask:
            bid_price = book_view.best_ask - cfg.tick_size
        if book_view.best_bid is not None and ask_price <= book_view.best_bid:
            ask_price = book_view.best_bid + cfg.tick_size

        # Smooth risk-increasing size throttling + toxicity cut.
        scaled_qty = max(1, int(round(cfg.base_qty * tox.size_multiplier)))
        if q > 0:
            buy_frac = max(0.0, 1.0 - (q_ratio ** cfg.skew_power))
            bid_qty = int(math.floor(scaled_qty * buy_frac))
            ask_qty = scaled_qty
        elif q < 0:
            sell_frac = max(0.0, 1.0 - (q_ratio ** cfg.skew_power))
            bid_qty = scaled_qty
            ask_qty = int(math.floor(scaled_qty * sell_frac))
        else:
            bid_qty = scaled_qty
            ask_qty = scaled_qty

        if q >= cfg.q_max or bid_price < cfg.tick_size or bid_price >= ask_price:
            bid_qty = 0
        if q <= -cfg.q_max or ask_price <= bid_price:
            ask_qty = 0
        if book_view.best_ask is not None and bid_price >= book_view.best_ask:
            bid_qty = 0
        if book_view.best_bid is not None and ask_price <= book_view.best_bid:
            ask_qty = 0

        bid_qty = min(bid_qty, max(0, cfg.q_max - q))
        ask_qty = min(ask_qty, max(0, cfg.q_max + q))

        live_ids = {o.order_id for o in book_view.own_open_orders}
        self._cancel_sent_step = {
            oid: st for oid, st in self._cancel_sent_step.items() if oid in live_ids
        }

        intents: list[OrderIntent] = []
        live_bids = [o for o in book_view.own_open_orders if o.side is Side.BUY]
        live_asks = [o for o in book_view.own_open_orders if o.side is Side.SELL]

        intents.extend(self._reconcile_side(Side.BUY, live_bids, bid_price, bid_qty, t))
        intents.extend(self._reconcile_side(Side.SELL, live_asks, ask_price, ask_qty, t))
        return intents

    def _reconcile_side(
        self,
        side: Side,
        live_orders: list[OwnOrder],
        target_price: int,
        target_qty: int,
        step: int,
    ) -> list[OrderIntent]:
        intents: list[OrderIntent] = []
        if target_qty <= 0:
            for o in live_orders:
                if o.order_id not in self._cancel_sent_step:
                    intents.append(OrderIntent.cancel(o.order_id))
                    self._cancel_sent_step[o.order_id] = step
            return intents

        if (
            len(live_orders) == 1
            and live_orders[0].price == target_price
            and live_orders[0].remaining == target_qty
        ):
            return intents

        for o in live_orders:
            if o.order_id not in self._cancel_sent_step:
                intents.append(OrderIntent.cancel(o.order_id))
                self._cancel_sent_step[o.order_id] = step

        intents.append(OrderIntent.place(side, target_price, target_qty))
        return intents

    def _cancel_all(
        self, live_orders: tuple[OwnOrder, ...], step: int
    ) -> list[OrderIntent]:
        intents: list[OrderIntent] = []
        for o in live_orders:
            if o.order_id not in self._cancel_sent_step:
                intents.append(OrderIntent.cancel(o.order_id))
                self._cancel_sent_step[o.order_id] = step
        return intents
