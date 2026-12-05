"""Agent interface shared by the market maker, baseline, and adversaries."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from mm.types import BookView, Fill, OrderIntent


@runtime_checkable
class AgentProtocol(Protocol):
    """Causal event-driven trading agent contract."""

    agent_id: str

    def on_event(
        self,
        book_view: BookView,
        own_fills: tuple[Fill, ...],
        t: int,
    ) -> list[OrderIntent]:
        """Return order intents given only public state and own account state."""
        ...
