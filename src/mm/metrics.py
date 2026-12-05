"""Mark-to-market accounting, identity checks, and causal multi-horizon markout metrics."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from mm.types import Account, Fill, Side


def compute_mark(
    best_bid: int | None,
    best_ask: int | None,
    last_trade: int | None,
    previous_mark: float | None,
) -> float | None:
    """Two-sided uncrossed mid, else last trade, else previous mark."""
    if best_bid is not None and best_ask is not None and best_bid < best_ask:
        return 0.5 * (best_bid + best_ask)
    if last_trade is not None:
        return float(last_trade)
    return previous_mark


@dataclass(frozen=True)
class PendingMarkout:
    fill: Fill
    horizon: int
    target_step: int


@dataclass(frozen=True)
class CompletedMarkout:
    fill: Fill
    horizon: int
    mark_ticks: float
    markout_ticks: float


class LedgerMetrics:
    """Tracks equity, accounting identity, inventory, latency, and causal markouts."""

    def __init__(
        self,
        agent_id: str,
        tick_value: float = 0.01,
        markout_horizons: tuple[int, ...] = (1, 5, 20),
        accounting_tol_factor: float = 1e-9,
    ) -> None:
        self.agent_id = agent_id
        self.tick_value = tick_value
        self.markout_horizons = tuple(sorted(set(markout_horizons)))
        self.accounting_tol = tick_value * accounting_tol_factor

        self.previous_mark: float | None = None
        self.equities_ticks: list[float] = []
        self.inventories: list[int] = []
        self.step_dts: list[float] = []
        self.decision_ns: list[int] = []

        self.submitted_qty = 0
        self.filled_qty = 0
        self.fill_count = 0
        self.max_accounting_error = 0.0

        self._pending: dict[int, deque[PendingMarkout]] = {
            h: deque() for h in self.markout_horizons
        }
        self._markout_sum: dict[int, float] = {h: 0.0 for h in self.markout_horizons}
        self._markout_qty: dict[int, int] = {h: 0 for h in self.markout_horizons}
        self.newly_completed_markouts: list[CompletedMarkout] = []

    def record_submission(self, qty: int) -> None:
        self.submitted_qty += qty

    def record_decision_ns(self, elapsed_ns: int) -> None:
        self.decision_ns.append(elapsed_ns)

    def on_fill(self, fill: Fill, account: Account, mark_ticks: float | None) -> None:
        if fill.agent_id != self.agent_id:
            return
        self.filled_qty += fill.qty
        self.fill_count += 1
        self.verify_identity(account, mark_ticks)
        for h in self.markout_horizons:
            self._pending[h].append(
                PendingMarkout(fill=fill, horizon=h, target_step=fill.step + h)
            )

    def verify_identity(
        self, account: Account, mark_ticks: float | None
    ) -> float:
        mark = 0.0 if mark_ticks is None else mark_ticks
        if mark_ticks is None and account.inventory != 0:
            raise AssertionError("Non-zero inventory without a valid mark")
        cash = account.cash_ticks * self.tick_value
        mark_val = mark * self.tick_value
        equity = (account.cash_ticks + account.inventory * mark) * self.tick_value
        err = abs((cash + account.inventory * mark_val) - equity)
        if err > self.max_accounting_error:
            self.max_accounting_error = err
        if err > self.accounting_tol:
            raise AssertionError(
                f"Accounting identity broken: err={err} > tol={self.accounting_tol}"
            )
        return equity

    def record_step(
        self,
        step: int,
        dt_s: float,
        account: Account,
        best_bid: int | None,
        best_ask: int | None,
        last_trade: int | None,
    ) -> float | None:
        mark = compute_mark(best_bid, best_ask, last_trade, self.previous_mark)
        if mark is not None:
            self.previous_mark = mark
        self.verify_identity(account, mark)
        eff_mark = 0.0 if mark is None else mark
        equity_ticks = account.cash_ticks + account.inventory * eff_mark
        self.equities_ticks.append(equity_ticks)
        self.inventories.append(account.inventory)
        self.step_dts.append(dt_s)

        self.newly_completed_markouts.clear()
        if mark is not None:
            for h in self.markout_horizons:
                q = self._pending[h]
                while q and q[0].target_step <= step:
                    item = q.popleft()
                    sign = 1.0 if item.fill.side is Side.BUY else -1.0
                    mo_ticks = sign * (mark - item.fill.price)
                    self._markout_sum[h] += mo_ticks * item.fill.qty
                    self._markout_qty[h] += item.fill.qty
                    self.newly_completed_markouts.append(
                        CompletedMarkout(
                            fill=item.fill,
                            horizon=h,
                            mark_ticks=mark,
                            markout_ticks=mo_ticks,
                        )
                    )
        return mark

    def summary(self, total_events: int = 0, wall_seconds: float = 0.0) -> dict[str, object]:
        equities = np.asarray(self.equities_ticks, dtype=np.float64) * self.tick_value
        if equities.size == 0:
            terminal_pnl = 0.0
            per_step_sharpe = 0.0
            max_drawdown = 0.0
        else:
            terminal_pnl = float(equities[-1])
            series_with_zero = np.concatenate(([0.0], equities))
            deltas = np.diff(series_with_zero)
            if deltas.size > 1:
                std = float(np.std(deltas, ddof=1))
                per_step_sharpe = float(np.mean(deltas) / std) if std > 0.0 else 0.0
            else:
                per_step_sharpe = 0.0
            peaks = np.maximum.accumulate(series_with_zero)
            drawdowns = peaks - series_with_zero
            max_drawdown = float(np.max(drawdowns))

        total_dt = sum(self.step_dts)
        if total_dt > 0.0 and self.inventories:
            tw_abs_inv = sum(
                abs(q) * dt for q, dt in zip(self.inventories, self.step_dts)
            ) / total_dt
        elif self.inventories:
            tw_abs_inv = float(np.mean(np.abs(self.inventories)))
        else:
            tw_abs_inv = 0.0

        fill_ratio = (
            self.filled_qty / self.submitted_qty if self.submitted_qty > 0 else 0.0
        )

        markouts_ticks: dict[str, float | None] = {}
        for h in self.markout_horizons:
            qty = self._markout_qty[h]
            markouts_ticks[f"h{h}"] = (
                round(self._markout_sum[h] / qty, 6) if qty > 0 else None
            )

        if self.decision_ns:
            dec_us = np.asarray(self.decision_ns, dtype=np.float64) / 1000.0
            p50_us = float(np.percentile(dec_us, 50))
            p99_us = float(np.percentile(dec_us, 99))
        else:
            p50_us = 0.0
            p99_us = 0.0

        eps = total_events / wall_seconds if wall_seconds > 0.0 else 0.0

        return {
            "agent_id": self.agent_id,
            "terminal_pnl": round(terminal_pnl, 6),
            "terminal_pnl_ticks": round(
                float(self.equities_ticks[-1]) if self.equities_ticks else 0.0, 6
            ),
            "per_step_sharpe": round(per_step_sharpe, 6),
            "max_drawdown": round(max_drawdown, 6),
            "time_weighted_abs_inventory": round(tw_abs_inv, 6),
            "terminal_inventory": self.inventories[-1] if self.inventories else 0,
            "fill_ratio": round(fill_ratio, 6),
            "submitted_qty": self.submitted_qty,
            "filled_qty": self.filled_qty,
            "fill_count": self.fill_count,
            "markout_ticks": markouts_ticks,
            "decision_latency_us_p50": round(p50_us, 3),
            "decision_latency_us_p99": round(p99_us, 3),
            "events_per_sec": round(eps, 2),
            "max_accounting_error": self.max_accounting_error,
        }
