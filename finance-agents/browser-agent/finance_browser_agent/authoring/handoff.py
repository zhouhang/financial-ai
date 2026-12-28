from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from finance_browser_agent.playwright_runner import (
    _wait_for_risk_to_clear_with_handoff,
)


@dataclass
class AuthoringHandoffRunner:
    coordinator: Any
    backend_factory: Any
    timeout_ms: int = 0
    poll_interval_ms: int = 250

    def __post_init__(self) -> None:
        if self.timeout_ms <= 0:
            self.timeout_ms = max(
                1000,
                int(os.getenv("BROWSER_AUTHORING_HANDOFF_TIMEOUT_MS", "2700000")),
            )
        self.poll_interval_ms = max(25, int(self.poll_interval_ms))

    def run(
        self,
        *,
        session: Any,
        session_id: str,
        event_loop: Any,
        cancel_event: Any,
    ) -> bool:
        return _wait_for_risk_to_clear_with_handoff(
            session.page,
            session.challenge_contexts(),
            timeout_ms=self.timeout_ms,
            poll_interval_ms=self.poll_interval_ms,
            sync_job_id="",
            control_context_id=session_id,
            context_type="authoring_session",
            coordinator=self.coordinator,
            backend_factory=self.backend_factory,
            chrome=session.chrome_handle,
            blocking_states={"RISK_VERIFICATION"},
            still_blocked_reason=(
                "安全验证尚未完成，请完成后再次点击“我已完成验证”"
            ),
            handoff_event_loop=event_loop,
            require_resume_request=True,
            cancel_event=cancel_event,
        )
