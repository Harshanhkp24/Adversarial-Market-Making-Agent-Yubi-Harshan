"""Exact Decimal tick conversion with ROUND_HALF_UP (float inputs rejected)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


class TickConverter:
    """Converts decimal price strings onto integer ticks without float rounding drift."""

    def __init__(self, tick_size: str | Decimal = "0.01") -> None:
        if isinstance(tick_size, float):
            raise TypeError("tick_size must be str or Decimal, not float")
        self.tick_size = Decimal(tick_size)
        if self.tick_size <= 0:
            raise ValueError("tick_size must be positive")

    def to_ticks(self, price: str | Decimal) -> int:
        if isinstance(price, float):
            raise TypeError("Float prices are not accepted; pass str or Decimal")
        try:
            d = price if isinstance(price, Decimal) else Decimal(price.strip())
        except (InvalidOperation, AttributeError) as exc:
            raise ValueError(f"Invalid price {price!r}") from exc
        ticks_dec = (d / self.tick_size).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        return int(ticks_dec)

    def to_decimal(self, ticks: int) -> Decimal:
        return Decimal(ticks) * self.tick_size

    def to_str(self, ticks: int) -> str:
        return str(self.to_decimal(ticks))
