"""Causal toxicity controls: O(1) Marked Hawkes intensities, VPIN, OFI, and completed markout."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

from mm.types import BookView, Fill, Side


@dataclass(frozen=True)
class ToxicityConfig:
    # O(1) Marked Hawkes parameters
    hawkes_mu: float = 0.5
    hawkes_beta: float = 6.0
    hawkes_alpha0: float = 0.35
    hawkes_kappa: float = 0.45

    # VPIN volume-bucket parameters
    vpin_bucket_volume: float = 12.0
    vpin_window_buckets: int = 8

    # Book OFI + completed markout parameters
    alpha_ofi: float = 0.12
    ofi_deadzone: float = 0.24
    alpha_markout: float = 0.20
    markout_horizon_steps: int = 5
    markout_scale_ticks: float = 1.8

    # Blend weights -> effective toxicity / VPIN score in [0, 1]
    w_vpin: float = 0.50
    w_ofi: float = 0.45
    w_markout: float = 0.85
    vpin_deadzone: float = 0.40

    # Size cut multiplier under toxicity
    size_cut_coef: float = 0.75
    min_size_mult: float = 0.2


@dataclass(frozen=True)
class ToxicitySnapshot:
    toxicity: float
    vpin: float
    signed_ofi: float
    lambda_buy: float
    lambda_sell: float
    ewma_markout: float
    size_multiplier: float


class MarkedHawkes:
    """Tracks buy/sell arrival intensities in O(1) recursive time."""

    def __init__(
        self,
        mu: float = 0.5,
        beta: float = 6.0,
        alpha0: float = 0.35,
        kappa: float = 0.45,
    ) -> None:
        self.mu = mu
        self.beta = beta
        self.alpha0 = alpha0
        self.kappa = kappa
        self.r_buy = 0.0
        self.r_sell = 0.0
        self._last_time_s: float | None = None

    @property
    def lambda_buy(self) -> float:
        return self.mu + self.r_buy

    @property
    def lambda_sell(self) -> float:
        return self.mu + self.r_sell

    def advance(self, time_s: float) -> None:
        if self._last_time_s is not None and time_s > self._last_time_s:
            dt = time_s - self._last_time_s
            decay = math.exp(-self.beta * dt)
            self.r_buy *= decay
            self.r_sell *= decay
        self._last_time_s = time_s

    def record_trade(self, side: Side, volume: int, time_s: float) -> None:
        self.advance(time_s)
        jump = self.alpha0 + self.kappa * math.log1p(max(0, volume))
        if side is Side.BUY:
            self.r_buy += jump
        else:
            self.r_sell += jump


class ToxicityOFI:
    """Causal toxicity estimator combining Marked Hawkes, VPIN, OFI, and elapsed markout."""

    def __init__(self, config: ToxicityConfig | None = None) -> None:
        self.config = config or ToxicityConfig()
        cfg = self.config
        self.hawkes = MarkedHawkes(
            mu=cfg.hawkes_mu,
            beta=cfg.hawkes_beta,
            alpha0=cfg.hawkes_alpha0,
            kappa=cfg.hawkes_kappa,
        )

        self._prev_bid: int | None = None
        self._prev_bid_size: int | None = None
        self._prev_ask: int | None = None
        self._prev_ask_size: int | None = None

        self._ewma_signed = 0.0
        self._ewma_abs = 0.0
        self._ewma_markout = 0.0
        self._pending_markouts: deque[tuple[Fill, int]] = deque()

        # VPIN bucket state
        self._cur_bucket_buy = 0.0
        self._cur_bucket_sell = 0.0
        self._bucket_imbalances: deque[float] = deque(maxlen=cfg.vpin_window_buckets)

        self._last_snapshot = ToxicitySnapshot(
            toxicity=0.0,
            vpin=0.0,
            signed_ofi=0.0,
            lambda_buy=cfg.hawkes_mu,
            lambda_sell=cfg.hawkes_mu,
            ewma_markout=0.0,
            size_multiplier=1.0,
        )

    @property
    def snapshot(self) -> ToxicitySnapshot:
        return self._last_snapshot

    def update(
        self,
        book_view: BookView,
        own_fills: tuple[Fill, ...],
        current_ref: float | None,
    ) -> ToxicitySnapshot:
        cfg = self.config

        # 1. Completed-horizon markouts only (no future-mid lookahead).
        for fill in own_fills:
            self._pending_markouts.append((fill, fill.step + cfg.markout_horizon_steps))

        if current_ref is not None:
            while self._pending_markouts and self._pending_markouts[0][1] <= book_view.step:
                fill, _ = self._pending_markouts.popleft()
                sign = 1.0 if fill.side is Side.BUY else -1.0
                mo = sign * (current_ref - fill.price)
                self._ewma_markout = (
                    (1.0 - cfg.alpha_markout) * self._ewma_markout
                    + cfg.alpha_markout * mo
                )

        # 2. O(1) Marked Hawkes decay + trade excitation + VPIN buckets.
        self.hawkes.advance(book_view.time_s)
        print_ofi = 0.0
        print_abs = 0.0
        for p in book_view.new_prints:
            self.hawkes.record_trade(p.aggressor_side, p.size, book_view.time_s)
            s = float(p.size)
            print_ofi += s if p.aggressor_side is Side.BUY else -s
            print_abs += s
            self._add_vpin_volume(p.aggressor_side, s)

        # 3. Top-of-book OFI = delta(V_bid) - delta(V_ask).
        book_ofi = 0.0
        book_abs = 0.0
        if (
            book_view.best_bid is not None
            and book_view.bid_size is not None
            and self._prev_bid is not None
            and self._prev_bid_size is not None
        ):
            if book_view.best_bid > self._prev_bid:
                bid_d = float(book_view.bid_size)
            elif book_view.best_bid == self._prev_bid:
                bid_d = float(book_view.bid_size - self._prev_bid_size)
            else:
                bid_d = -float(self._prev_bid_size)
            book_ofi += bid_d
            book_abs += abs(bid_d)

        if (
            book_view.best_ask is not None
            and book_view.ask_size is not None
            and self._prev_ask is not None
            and self._prev_ask_size is not None
        ):
            if book_view.best_ask < self._prev_ask:
                ask_d = -float(book_view.ask_size)
            elif book_view.best_ask == self._prev_ask:
                ask_d = -float(book_view.ask_size - self._prev_ask_size)
            else:
                ask_d = float(self._prev_ask_size)
            book_ofi += ask_d
            book_abs += abs(ask_d)

        self._prev_bid = book_view.best_bid
        self._prev_bid_size = book_view.bid_size
        self._prev_ask = book_view.best_ask
        self._prev_ask_size = book_view.ask_size

        total_ofi = book_ofi + print_ofi
        total_abs = book_abs + print_abs
        self._ewma_signed = (
            (1.0 - cfg.alpha_ofi) * self._ewma_signed + cfg.alpha_ofi * total_ofi
        )
        self._ewma_abs = (
            (1.0 - cfg.alpha_ofi) * self._ewma_abs + cfg.alpha_ofi * total_abs
        )

        signed_ofi = self._ewma_signed / max(self._ewma_abs, 1.0)
        signed_ofi = max(-1.0, min(1.0, signed_ofi))
        raw_ofi_int = abs(signed_ofi)
        ofi_intensity = (
            0.0
            if raw_ofi_int <= cfg.ofi_deadzone
            else (raw_ofi_int - cfg.ofi_deadzone) / max(1e-6, 1.0 - cfg.ofi_deadzone)
        )

        raw_vpin = self._current_vpin()
        vpin_excess = (
            0.0
            if raw_vpin <= cfg.vpin_deadzone
            else (raw_vpin - cfg.vpin_deadzone) / max(1e-6, 1.0 - cfg.vpin_deadzone)
        )

        adverse_score = max(
            0.0, min(1.0, -self._ewma_markout / max(cfg.markout_scale_ticks, 1e-6))
        )
        toxicity = min(
            1.0,
            cfg.w_vpin * vpin_excess
            + cfg.w_ofi * ofi_intensity
            + cfg.w_markout * adverse_score,
        )
        size_mult = max(cfg.min_size_mult, 1.0 - cfg.size_cut_coef * toxicity)

        self._last_snapshot = ToxicitySnapshot(
            toxicity=toxicity,
            vpin=raw_vpin,
            signed_ofi=signed_ofi,
            lambda_buy=self.hawkes.lambda_buy,
            lambda_sell=self.hawkes.lambda_sell,
            ewma_markout=self._ewma_markout,
            size_multiplier=size_mult,
        )
        return self._last_snapshot

    def _add_vpin_volume(self, side: Side, volume: float) -> None:
        bucket_cap = self.config.vpin_bucket_volume
        rem = volume
        while rem > 0.0:
            cur_total = self._cur_bucket_buy + self._cur_bucket_sell
            space = bucket_cap - cur_total
            take = min(rem, space)
            if side is Side.BUY:
                self._cur_bucket_buy += take
            else:
                self._cur_bucket_sell += take
            rem -= take
            if cur_total + take >= bucket_cap - 1e-9:
                imb = abs(self._cur_bucket_buy - self._cur_bucket_sell) / bucket_cap
                self._bucket_imbalances.append(min(1.0, imb))
                self._cur_bucket_buy = 0.0
                self._cur_bucket_sell = 0.0

    def _current_vpin(self) -> float:
        if self._bucket_imbalances:
            return sum(self._bucket_imbalances) / len(self._bucket_imbalances)
        cur_total = self._cur_bucket_buy + self._cur_bucket_sell
        if cur_total <= 0.0:
            return 0.0
        return min(1.0, abs(self._cur_bucket_buy - self._cur_bucket_sell) / cur_total)
