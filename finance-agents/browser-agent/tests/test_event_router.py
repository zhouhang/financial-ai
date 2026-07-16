from __future__ import annotations

from finance_browser_agent.event_router import BrowserAgentEventRouter, handoff_event_handler


async def test_event_router_stops_after_first_handler_accepts_event() -> None:
    calls = []

    async def skip(event):
        calls.append(("skip", event["event"]))
        return False

    async def accept(event):
        calls.append(("accept", event["event"]))
        return True

    async def unreachable(event):
        calls.append(("unreachable", event["event"]))
        return True

    router = BrowserAgentEventRouter([skip, accept, unreachable])
    await router.handle_event({"event": "authoring_start"})

    assert calls == [("skip", "authoring_start"), ("accept", "authoring_start")]


async def test_handoff_wrapper_only_claims_handoff_events() -> None:
    class Coordinator:
        def __init__(self):
            self.events = []

        async def handle_event(self, event):
            self.events.append(event)

    coordinator = Coordinator()
    handler = handoff_event_handler(coordinator)

    assert await handler({"event": "authoring_start"}) is False
    assert await handler({"event": "handoff_start"}) is True
    assert coordinator.events == [{"event": "handoff_start"}]
