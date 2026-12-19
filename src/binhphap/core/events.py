"""Decoupled async EventBus for internal component communication."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Awaitable, Callable, DefaultDict, Dict, List

logger = logging.getLogger("binhphap.events")

EventPayload = Dict[str, object]
EventHandler = Callable[[str, EventPayload], Awaitable[None]]


class EventBus:
    """In-process async event bus with subscriber error isolation."""

    def __init__(self) -> None:
        self._subscribers: DefaultDict[str, List[EventHandler]] = defaultdict(list)

    def subscribe(self, event_name: str, handler: EventHandler) -> None:
        if handler not in self._subscribers[event_name]:
            self._subscribers[event_name].append(handler)

    def unsubscribe(self, event_name: str, handler: EventHandler) -> None:
        if handler in self._subscribers[event_name]:
            self._subscribers[event_name].remove(handler)

    async def publish(self, event_name: str, payload: EventPayload) -> None:
        handlers = list(self._subscribers.get(event_name, [])) + list(self._subscribers.get("*", []))
        if not handlers:
            return
        results = await asyncio.gather(
            *(self._safe_invoke(handler, event_name, payload) for handler in handlers),
            return_exceptions=False,
        )
        _ = results

    async def _safe_invoke(self, handler: EventHandler, event_name: str, payload: EventPayload) -> None:
        try:
            await handler(event_name, payload)
        except Exception as exc:
            logger.exception("Event handler failed for '%s': %s", event_name, exc)
