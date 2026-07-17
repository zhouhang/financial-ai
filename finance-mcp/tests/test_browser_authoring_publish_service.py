from __future__ import annotations

import json

import pytest

from browser_playbook import authoring_publish_service as service
from browser_playbook import template_lifecycle_service


class PublishState:
    def __init__(self, validations: list[dict], *, draft_revision: int = 2) -> None:
        self.session = {
            "id": "s1",
            "status": "draft_ready",
            "result_contract": {},
            "browser_profile_reference": "profile-current",
            "template_key": None,
            "published_template_version": None,
        }
        self.draft = {
            "revision": draft_revision,
            "playbook_body": {
                "playbook_id": "orders",
                "title": "Orders",
                "target": {"platform": "shop", "business_object": "order"},
                "steps": [],
            },
            "generation_summary": {"source": "authoring"},
        }
        self.validations = validations
        self.templates: list[dict] = []
        self.insert_count = 0
        self.commits = 0


class FakeCursor:
    def __init__(self, state: PublishState) -> None:
        self.state = state
        self.result = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query, params=None) -> None:
        normalized = " ".join(str(query).split())
        params = params or ()
        if "FROM browser_template_authoring_sessions" in normalized:
            self.result = dict(self.state.session)
            return
        if "FROM browser_collection_system_templates" in normalized and "authoring_session_id" in normalized:
            self.result = next(
                (
                    dict(item)
                    for item in self.state.templates
                    if item.get("authoring_session_id") == params[0]
                    and item.get("template_key") == params[1]
                    and item.get("version") == params[2]
                ),
                None,
            )
            return
        if "FROM browser_template_authoring_drafts" in normalized:
            self.result = dict(self.state.draft)
            return
        if "FROM browser_template_authoring_validations" in normalized:
            self.result = sorted(
                (dict(item) for item in self.state.validations),
                key=lambda item: item["created_at"],
                reverse=True,
            )
            return
        if "COALESCE(MAX(version),0)+1" in normalized:
            versions = [
                int(item["version"])
                for item in self.state.templates
                if item["template_key"] == params[0]
            ]
            self.result = {"next_version": max(versions, default=0) + 1}
            return
        if normalized.startswith("UPDATE browser_collection_system_templates SET status='deprecated'"):
            for item in self.state.templates:
                if item["template_key"] == params[0] and item["status"] == "published":
                    item["status"] = "deprecated"
            self.result = None
            return
        if normalized.startswith("INSERT INTO browser_collection_system_templates"):
            template = {
                "template_key": params[0],
                "version": params[1],
                "verification_result": json.loads(params[11]),
                "parent_version": params[12],
                "authoring_session_id": params[13],
                "status": "published",
            }
            self.state.templates.append(template)
            self.state.insert_count += 1
            self.result = dict(template)
            return
        if normalized.startswith("UPDATE browser_template_authoring_sessions SET status='published'"):
            self.state.session.update(
                {
                    "status": "published",
                    "template_key": params[0],
                    "published_template_version": params[1],
                }
            )
            self.result = None
            return
        raise AssertionError(f"Unexpected SQL: {normalized}")

    def fetchone(self):
        return self.result

    def fetchall(self):
        return list(self.result or [])


class FakeConn:
    def __init__(self, state: PublishState) -> None:
        self.state = state
        self.cursor_instance = FakeCursor(state)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def cursor(self, **_kwargs):
        return self.cursor_instance

    def commit(self) -> None:
        self.state.commits += 1


def _install(monkeypatch, state: PublishState) -> None:
    monkeypatch.setattr(service.auth_db, "get_conn", lambda: FakeConn(state))
    monkeypatch.setattr(service.auth_db, "_normalize_record", lambda value: value)


def _validation(
    validation_type: str,
    status: str,
    profile: str,
    *,
    draft_revision: int = 2,
    created_at: int,
) -> dict:
    return {
        "validation_type": validation_type,
        "browser_profile_reference": profile,
        "status": status,
        "result_summary": {"draft_revision": draft_revision},
        "created_at": created_at,
    }


def _publish(monkeypatch, state: PublishState) -> dict:
    _install(monkeypatch, state)
    return service.publish_session(session_id="s1", created_by="admin")


def test_publish_defaults_to_zero_samples_after_current_draft_replay(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState([_validation("replay", "success", "profile-current", created_at=1)])

    result = _publish(monkeypatch, state)

    assert result["verification_result"] == {"replay": True, "sample_profiles": []}
    assert state.insert_count == 1


def test_new_draft_invalidates_old_replay_success(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState(
        [_validation("replay", "success", "profile-current", draft_revision=1, created_at=1)],
        draft_revision=2,
    )

    with pytest.raises(ValueError, match="本账号重放尚未通过"):
        _publish(monkeypatch, state)

    assert state.insert_count == 0


def test_latest_failed_replay_overrides_earlier_success_on_same_draft(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState(
        [
            _validation("replay", "success", "profile-current", created_at=1),
            _validation("replay", "failed", "profile-current", created_at=2),
        ]
    )

    with pytest.raises(ValueError, match="本账号重放尚未通过"):
        _publish(monkeypatch, state)


def test_missing_replay_never_allows_publish(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState(
        [_validation("sample", "success", "profile-a", created_at=1)]
    )

    with pytest.raises(ValueError, match="本账号重放尚未通过"):
        _publish(monkeypatch, state)


def test_samples_use_latest_distinct_successful_profile_results(monkeypatch) -> None:
    monkeypatch.setenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", "2")
    state = PublishState(
        [
            _validation("replay", "success", "profile-current", created_at=1),
            _validation("sample", "success", "profile-a", created_at=2),
            _validation("sample", "failed", "profile-a", created_at=3),
            _validation("sample", "success", "profile-b", created_at=4),
            _validation("sample", "success", "profile-c", created_at=5),
        ]
    )

    result = _publish(monkeypatch, state)

    assert result["verification_result"] == {
        "replay": True,
        "sample_profiles": ["profile-b", "profile-c"],
    }


@pytest.mark.parametrize(
    "samples",
    [
        [],
        [_validation("sample", "success", "profile-a", created_at=2)],
    ],
)
def test_positive_sample_threshold_rejects_too_few_profiles(monkeypatch, samples) -> None:
    monkeypatch.setenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", "2")
    state = PublishState(
        [_validation("replay", "success", "profile-current", created_at=1), *samples]
    )

    with pytest.raises(ValueError, match="至少需要 2 个抽样 Profile 验证通过"):
        _publish(monkeypatch, state)


@pytest.mark.parametrize("configured", ["-1", "abc", "1.5", ""])
def test_required_sample_count_rejects_invalid_configuration(monkeypatch, configured) -> None:
    monkeypatch.setenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", configured)
    state = PublishState([_validation("replay", "success", "profile-current", created_at=1)])

    with pytest.raises(ValueError, match="BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT 必须是非负整数"):
        _publish(monkeypatch, state)


def test_publish_is_idempotent_for_already_published_session(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState([_validation("replay", "success", "profile-current", created_at=1)])

    first = _publish(monkeypatch, state)
    second = _publish(monkeypatch, state)

    assert first["version"] == second["version"] == 1
    assert state.insert_count == 1


def test_upgrade_failure_does_not_fail_publish_or_create_duplicate_version(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState([_validation("replay", "success", "profile-current", created_at=1)])
    state.templates.append(
        {
            "template_key": "orders",
            "version": 1,
            "status": "published",
            "authoring_session_id": None,
        }
    )

    def fail_upgrade(**_kwargs):
        raise RuntimeError("raw upgrade details")

    monkeypatch.setattr(template_lifecycle_service, "upgrade_tasks", fail_upgrade)

    first = _publish(monkeypatch, state)
    second = _publish(monkeypatch, state)

    assert first["version"] == 2
    assert first["upgrade_status"] == "failed"
    assert first["upgrade_error"] == "task upgrade failed"
    assert "raw upgrade details" not in json.dumps(first)
    assert second["version"] == 2
    assert state.insert_count == 1


def test_successful_upgrade_returns_upgrade_batch(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState([_validation("replay", "success", "profile-current", created_at=1)])
    state.templates.append(
        {
            "template_key": "orders",
            "version": 1,
            "status": "published",
            "authoring_session_id": None,
        }
    )
    monkeypatch.setattr(
        template_lifecycle_service,
        "upgrade_tasks",
        lambda **_kwargs: {"id": "upgrade-1", "status": "completed"},
    )

    result = _publish(monkeypatch, state)

    assert result["upgrade_batch"] == {"id": "upgrade-1", "status": "completed"}
