"""Shared value types. Book views carry public state and the caller's own orders only."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Side(Enum):
    BUY = "BUY"
    SELL = "SELL"

    def opposite(self) -> Side:
        return Side.SELL if self is Side.BUY else Side.BUY


class OrderState(Enum):
    NEW = "NEW"
    PENDING = "PENDING"
    OPEN = "OPEN"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"


LIVE_STATES = frozenset(
    {OrderState.PENDING, OrderState.OPEN, OrderState.PARTIALLY_FILLED}
)
BOOK_STATES = frozenset({OrderState.OPEN, OrderState.PARTIALLY_FILLED})
DEAD_STATES = frozenset(
    {OrderState.FILLED, OrderState.CANCELED, OrderState.REJECTED}
)


class IllegalTransition(Exception):
    """Raised when a caller tries to fill, cancel, or move a dead order."""


@dataclass
class Order:
    order_id: int
    agent_id: str
    side: Side
    price: int
    qty: int
    remaining: int
    filled: int
    state: OrderState
    created_step: int


@dataclass(frozen=True)
class OrderIntent:
    action: str
    side: Side | None = None
    price: int | None = None
    qty: int | None = None
    order_id: int | None = None

    @staticmethod
    def place(side: Side, price: int, qty: int) -> OrderIntent:
        return OrderIntent(action="place", side=side, price=price, qty=qty)

    @staticmethod
    def cancel(order_id: int) -> OrderIntent:
        return OrderIntent(action="cancel", order_id=order_id)


@dataclass(frozen=True)
class Fill:
    order_id: int
    agent_id: str
    side: Side
    price: int
    qty: int
    aggressor: bool
    step: int


@dataclass(frozen=True)
class PublicPrint:
    print_id: int
    price: int
    size: int
    aggressor_side: Side
    step: int


@dataclass(frozen=True)
class OwnOrder:
    order_id: int
    side: Side
    price: int
    remaining: int
    state: OrderState


@dataclass
class Account:
    cash_ticks: int = 0
    inventory: int = 0


@dataclass(frozen=True)
class BookView:
    """Public book plus this agent's inventory, fills, and working orders.

    Latent fair value, rival inventories, and rival order ids are not fields.
    """

    step: int
    time_s: float
    tau: float
    best_bid: int | None
    best_ask: int | None
    bid_size: int | None
    ask_size: int | None
    last_trade: int | None
    recent_prints: tuple[PublicPrint, ...]
    new_prints: tuple[PublicPrint, ...]
    own_open_orders: tuple[OwnOrder, ...]
    own_fills: tuple[Fill, ...]
    inventory: int
    cash_ticks: int

    @property
    def reference_price(self) -> int | None:
        if (
            self.best_bid is not None
            and self.best_ask is not None
            and self.best_bid < self.best_ask
        ):
            return (self.best_bid + self.best_ask) // 2
        return self.last_trade
