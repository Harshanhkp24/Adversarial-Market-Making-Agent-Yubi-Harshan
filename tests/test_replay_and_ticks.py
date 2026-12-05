"""Tests for Decimal TickConverter and historical L1/L2/TRADE replay."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from mm.replay import ReplayAdapter, ReplayEvent, load_replay_csv
from mm.ticks import TickConverter
from mm.types import Side

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_tick_converter_round_half_up_and_rejects_float() -> None:
    conv = TickConverter("0.01")
    # Classic banker's-rounding vs ROUND_HALF_UP boundary: 100.005 -> 10001 (not 10000).
    assert conv.to_ticks("100.005") == 10001
    assert conv.to_ticks("100.015") == 10002
    assert conv.to_ticks(Decimal("100.004")) == 10000

    with pytest.raises(TypeError):
        TickConverter(0.01)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        conv.to_ticks(100.01)  # type: ignore[arg-type]


def test_replay_sequence_gap_pulls_quotes_and_stops() -> None:
    conv = TickConverter("0.01")
    events = load_replay_csv(FIXTURES / "replay_gap.csv", converter=conv)
    adapter = ReplayAdapter(tick_value=0.01)
    report = adapter.run(events)

    assert report["stream_valid"] is False
    assert "sequence_gap" in str(report["stop_reason"])
    assert report["processed_events"] == 3  # stopped before event index 3 (seq=4)
    assert adapter.registry.live_orders("mm") == []


def test_replay_ok_fixture_and_queue_haircut() -> None:
    conv = TickConverter("0.01")
    events = load_replay_csv(FIXTURES / "replay_ok.csv", converter=conv)

    full = ReplayAdapter(queue_haircut=1.0, tick_value=0.01).run(events)
    half = ReplayAdapter(queue_haircut=0.5, tick_value=0.01).run(events)
    zero = ReplayAdapter(queue_haircut=0.0, tick_value=0.01).run(events)

    assert full["stream_valid"] is True
    assert full["model_assumptions"]["queue_haircut"] == 1.0  # type: ignore[index]
    assert full["mm"]["filled_qty"] >= half["mm"]["filled_qty"]  # type: ignore[index]
    assert zero["mm"]["filled_qty"] == 0  # type: ignore[index]


def test_replay_crossed_historical_book_does_not_quote_inside() -> None:
    events = [
        ReplayEvent(ts_ns=1_000_000, event_type="L1", bid_price_ticks=102, bid_size=5, ask_price_ticks=100, ask_size=5),
        ReplayEvent(ts_ns=2_000_000, event_type="TRADE", price_ticks=101, size=2, aggressor_side=Side.BUY),
    ]
    adapter = ReplayAdapter(tick_value=0.01)
    report = adapter.run(events)
    assert report["stream_valid"] is True
    assert adapter.registry.live_orders("mm") == []
    assert adapter.metrics.max_accounting_error <= 1e-11
