from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from browser_playbook import authoring_validation_repository as repository


class ValidationState:
    def __init__(self, *, draft_revision: int = 2) -> None:
        self.session = {
            "id": "s1",
            "status": "validating",
            "browser_profile_reference": "profile-current",
        }
        self.draft_revision = draft_revision
        self.validations: list[dict] = []
        self.commits = 0


class FakeCursor:
    def __init__(self, state: ValidationState) -> None:
        self.state = state
        self.result = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, params=()) -> None:
        normalized = " ".join(str(sql).split())
        if "FROM browser_template_authoring_sessions" in normalized and "FOR UPDATE" in normalized:
            self.result = dict(self.state.session)
            return
        if "FROM browser_template_authoring_drafts" in normalized:
            self.result = {"revision": self.state.draft_revision}
            return
        if normalized.startswith("INSERT INTO browser_template_authoring_validations"):
            record = {
                "id": f"v{len(self.state.validations) + 1}",
                "session_id": params[0],
                "validation_type": params[1],
                "browser_profile_reference": params[2],
                "status": params[3],
                "result_summary": json.loads(params[4]),
                "failed_step_id": params[5],
                "error_message": params[6],
                "created_at": datetime.now(timezone.utc),
                "completed_at": params[7],
            }
            self.state.validations.append(record)
            self.result = dict(record)
            return
        if "FROM browser_template_authoring_validations" in normalized:
            self.result = [
                dict(item)
                for item in reversed(self.state.validations)
            ]
            return
        if normalized.startswith("UPDATE browser_template_authoring_sessions SET status"):
            self.state.session["status"] = params[0]
            self.result = None
            return
        raise AssertionError(f"Unexpected SQL: {normalized}")

    def fetchone(self):
        return self.result

    def fetchall(self):
        return list(self.result or [])


class FakeConnection:
    def __init__(self, state: ValidationState) -> None:
        self.state = state
        self.cursor_value = FakeCursor(state)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def cursor(self, **_kwargs):
        return self.cursor_value

    def commit(self) -> None:
        self.state.commits += 1


def _install(monkeypatch, state: ValidationState) -> None:
    monkeypatch.setattr(repository.auth_db, "get_conn", lambda: FakeConnection(state))
    monkeypatch.setattr(repository.auth_db, "_normalize_record", lambda value: value)


def _save(
    *,
    state: ValidationState,
    validation_type: str,
    status: str,
    draft_revision: int,
    profile: str = "profile-current",
) -> dict:
    state.session["status"] = "validating"
    return repository.save_validation(
        session_id="s1",
        validation={
            "validation_type": validation_type,
            "browser_profile_reference": profile,
            "status": status,
            "draft_revision": draft_revision,
            "result_summary": {"record_count": 1},
        },
    )


def test_replay_success_persists_revision_and_updates_status_in_one_transaction(monkeypatch) -> None:
    state = ValidationState(draft_revision=2)
    _install(monkeypatch, state)

    record = _save(
        state=state,
        validation_type="replay",
        status="success",
        draft_revision=2,
    )

    assert record["result_summary"] == {"record_count": 1, "draft_revision": 2}
    assert state.session["status"] == "ready_to_publish"
    assert state.commits == 1


def test_failed_or_wrong_profile_replay_returns_session_to_draft_ready(monkeypatch) -> None:
    for status, profile in (
        ("failed", "profile-current"),
        ("success", "profile-other"),
    ):
        state = ValidationState(draft_revision=2)
        _install(monkeypatch, state)

        _save(
            state=state,
            validation_type="replay",
            status=status,
            draft_revision=2,
            profile=profile,
        )

        assert state.session["status"] == "draft_ready"
        assert state.commits == 1


def test_stale_draft_validation_is_rejected(monkeypatch) -> None:
    state = ValidationState(draft_revision=2)
    _install(monkeypatch, state)

    with pytest.raises(ValueError, match="Playbook 草稿已过期"):
        _save(
            state=state,
            validation_type="replay",
            status="success",
            draft_revision=1,
        )

    assert state.validations == []
    assert state.session["status"] == "validating"
    assert state.commits == 0


def test_validation_after_correction_is_rejected(monkeypatch) -> None:
    state = ValidationState(draft_revision=2)
    state.session["status"] = "exploring"
    _install(monkeypatch, state)

    with pytest.raises(ValueError, match="验证结果已过期"):
        repository.save_validation(
            session_id="s1",
            validation={
                "validation_type": "replay",
                "browser_profile_reference": "profile-current",
                "status": "success",
                "draft_revision": 2,
            },
        )

    assert state.validations == []
    assert state.session["status"] == "exploring"
    assert state.commits == 0


def test_sample_status_depends_on_latest_replay_for_current_draft(monkeypatch) -> None:
    state = ValidationState(draft_revision=2)
    _install(monkeypatch, state)
    _save(state=state, validation_type="replay", status="success", draft_revision=2)
    _save(
        state=state,
        validation_type="sample",
        status="success",
        draft_revision=2,
        profile="profile-sample",
    )
    assert state.session["status"] == "ready_to_publish"

    _save(state=state, validation_type="replay", status="failed", draft_revision=2)
    _save(
        state=state,
        validation_type="sample",
        status="success",
        draft_revision=2,
        profile="profile-other",
    )
    assert state.session["status"] == "draft_ready"


def test_sample_rejects_replay_profile_at_repository_boundary(monkeypatch) -> None:
    state = ValidationState(draft_revision=2)
    _install(monkeypatch, state)

    with pytest.raises(ValueError, match="抽样验证 Profile 必须与重放 Profile 不同"):
        _save(
            state=state,
            validation_type="sample",
            status="success",
            draft_revision=2,
        )

    assert state.validations == []
    assert state.commits == 0


def test_repository_readiness_matches_two_sample_publish_gate(monkeypatch) -> None:
    monkeypatch.setenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", "2")
    state = ValidationState(draft_revision=2)
    _install(monkeypatch, state)

    _save(state=state, validation_type="replay", status="success", draft_revision=2)
    assert state.session["status"] == "draft_ready"

    _save(
        state=state,
        validation_type="sample",
        status="success",
        draft_revision=2,
        profile="profile-a",
    )
    assert state.session["status"] == "draft_ready"

    _save(
        state=state,
        validation_type="sample",
        status="failed",
        draft_revision=2,
        profile="profile-a",
    )
    assert state.session["status"] == "draft_ready"

    _save(
        state=state,
        validation_type="sample",
        status="success",
        draft_revision=2,
        profile="profile-b",
    )
    assert state.session["status"] == "draft_ready"

    _save(
        state=state,
        validation_type="sample",
        status="success",
        draft_revision=2,
        profile="profile-a",
    )
    assert state.session["status"] == "ready_to_publish"
