from __future__ import annotations

from typing import Any

from browser_playbook import authoring_repository as repository


class FakeCursor:
    def __init__(self) -> None:
        self.sequence = 0
        self.session_status = "published"
        self.last_result: dict[str, Any] | None = None
        self.executed: list[tuple[str, tuple[Any, ...]]] = []

    def execute(self, sql, params=()) -> None:
        normalized = " ".join(sql.split())
        self.executed.append((normalized, tuple(params)))
        if normalized.startswith("UPDATE browser_template_authoring_sessions SET status = 'cancelled'"):
            self.last_result = None if self.session_status in {"published", "cancelled"} else {
                "id": params[0],
                "status": "cancelled",
            }
        elif (
            normalized.startswith("UPDATE browser_template_authoring_sessions SET")
            and "status NOT IN ('published', 'cancelled')" in normalized
        ):
            self.last_result = None if self.session_status in {"published", "cancelled"} else {
                "id": params[-1],
                "status": params[0],
            }
        elif normalized.startswith("SELECT * FROM browser_template_authoring_sessions"):
            self.last_result = {"id": params[0], "status": self.session_status}
        elif "SELECT id FROM browser_template_authoring_sessions" in normalized:
            self.last_result = {"id": params[0]}
        elif "COALESCE(MAX(sequence_no)" in normalized:
            self.sequence += 1
            self.last_result = {"sequence_no": self.sequence}
        elif "INSERT INTO browser_template_authoring_events" in normalized:
            self.last_result = {
                "session_id": params[0],
                "sequence_no": params[1],
                "event_type": params[2],
                "actor": params[3],
                "event_summary": params[4],
            }

    def fetchone(self):
        return self.last_result

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeConnection:
    def __init__(self) -> None:
        self.cursor_value = FakeCursor()
        self.commits = 0

    def cursor(self, **_kwargs):
        return self.cursor_value

    def commit(self) -> None:
        self.commits += 1

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_append_event_allocates_next_sequence_under_session_lock(monkeypatch) -> None:
    connection = FakeConnection()
    monkeypatch.setattr(repository.auth_db, "get_conn", lambda: connection)

    first = repository.append_event(
        session_id="11111111-1111-1111-1111-111111111111",
        event_type="assistant_delta",
        actor="agent",
        summary={"text": "正在观察页面"},
    )
    second = repository.append_event(
        session_id="11111111-1111-1111-1111-111111111111",
        event_type="tool_started",
        actor="browser_agent",
        summary={"tool": "observe_page"},
    )

    assert second["sequence_no"] == first["sequence_no"] + 1
    assert connection.commits == 2
    assert any("FOR UPDATE" in sql for sql, _params in connection.cursor_value.executed)


def test_update_session_rejects_non_allowlisted_fields() -> None:
    try:
        repository.update_session("s1", {"natural_language_goal": "replace it"})
    except ValueError as exc:
        assert str(exc) == "不允许更新字段: natural_language_goal"
    else:
        raise AssertionError("expected ValueError")


def test_cancel_session_does_not_overwrite_published_terminal_status(monkeypatch) -> None:
    connection = FakeConnection()
    monkeypatch.setattr(repository.auth_db, "get_conn", lambda: connection)
    monkeypatch.setattr(repository.auth_db, "_normalize_record", lambda value: value)

    session = repository.cancel_session("s1")

    assert session["status"] == "published"
    assert any(
        "status NOT IN ('published', 'cancelled')" in sql
        for sql, _params in connection.cursor_value.executed
    )


def test_update_session_does_not_overwrite_published_terminal_status(monkeypatch) -> None:
    connection = FakeConnection()
    monkeypatch.setattr(repository.auth_db, "get_conn", lambda: connection)
    monkeypatch.setattr(repository.auth_db, "_normalize_record", lambda value: value)

    session = repository.update_session("s1", {"status": "exploring"})

    assert session["status"] == "published"
    assert any(
        "status NOT IN ('published', 'cancelled')" in sql
        for sql, _params in connection.cursor_value.executed
    )
