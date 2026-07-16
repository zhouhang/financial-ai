from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

EventHandler = Callable[[dict[str, Any]], Awaitable[bool]]


class BrowserAgentEventRouter:
    def __init__(self, handlers: list[EventHandler]) -> None:
        self._handlers = list(handlers)

    async def handle_event(self, event: dict[str, Any]) -> None:
        for handler in self._handlers:
            if await handler(event):
                return


def handoff_event_handler(coordinator: Any) -> EventHandler:
    async def handle(event: dict[str, Any]) -> bool:
        if not str(event.get("event") or "").startswith("handoff_"):
            return False
        await coordinator.handle_event(event)
        return True

    return handle
