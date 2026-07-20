from __future__ import annotations

import json

import pytest

from browser_playbook import authoring_publish_service as service
from browser_playbook import template_lifecycle_service
from browser_playbook.authoring_integrity import json_payload_digest


UNSAFE_PERSISTENCE_ERROR = "内容包含禁止持久化的凭证信息"


def test_persistence_guard_rejects_sensitive_url_query() -> None:
    with pytest.raises(ValueError, match=UNSAFE_PERSISTENCE_ERROR):
        service.validate_persisted_authoring_payload(
            {
                "replay_steps": [
                    {
                        "action": "navigate",
                        "url": "https://mail.example/inbox?token=fixture-secret-token",
                    }
                ]
            }
        )


@pytest.mark.parametrize(
    "text",
    (
        "邮箱buyer@example.com，密码19861201",
        "用户名alice，密码huntertwo",
        "用户名张三，密码测试123",
        "用户名李四，密码测试口令",
    ),
)
def test_persistence_guard_rejects_compact_credentials(text: str) -> None:
    with pytest.raises(ValueError, match=UNSAFE_PERSISTENCE_ERROR):
        service.validate_persisted_authoring_payload({"summary": text})


def test_persistence_guard_allows_mailbox_business_description_with_ordinal() -> None:
    service.validate_persisted_authoring_payload(
        {
            "summary": "成功从163邮箱收件箱第5封邮件下载电子发票PDF",
            "description": "从163邮箱收件箱第5封邮件下载电子发票PDF",
        }
    )


def test_persistence_guard_allows_compact_credential_field_description() -> None:
    service.validate_persisted_authoring_payload({"summary": "密码策略说明"})


class PublishState:
    def __init__(self, validations: list[dict], *, draft_revision: int = 2) -> None:
        self.session = {
            "id": "s1",
            "status": "ready_to_publish",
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
            "generation_summary": {
                "source": "authoring",
                "result_contract_digest": json_payload_digest({}),
            },
        }
        self.validations = validations
        self.templates: list[dict] = []
        self.insert_count = 0
        self.commits = 0
        self.rollbacks = 0
        self.events: list[str] = []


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
        if "pg_advisory_lock" in normalized:
            self.state.events.append(f"lock:{params[0]}")
            self.result = {"pg_advisory_lock": None}
            return
        if "pg_advisory_unlock" in normalized:
            self.state.events.append(f"unlock:{params[0]}")
            self.result = {"pg_advisory_unlock": True}
            return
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
        if (
            "FROM browser_collection_system_templates" in normalized
            and "status='published'" in normalized
            and "ORDER BY version DESC" in normalized
        ):
            published = [
                item
                for item in self.state.templates
                if item["template_key"] == params[0] and item["status"] == "published"
            ]
            self.result = dict(max(published, key=lambda item: item["version"])) if published else None
            self.state.events.append("load_previous_published")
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
            self.state.events.append("allocate_version")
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
            self.state.events.append("insert_template")
            template = {
                "template_key": params[0],
                "version": params[1],
                "playbook_body": json.loads(params[7]),
                "credential_schema": json.loads(params[8]),
                "verification_result": json.loads(params[11]),
                "parent_version": params[12],
                "authoring_session_id": params[13],
                "result_contract": json.loads(params[14]),
                "generation_summary": json.loads(params[15]),
                "status": "published",
            }
            self.state.templates.append(template)
            self.state.insert_count += 1
            self.result = dict(template)
            return
        if normalized.startswith("UPDATE browser_collection_system_templates SET verification_result"):
            verification = json.loads(params[0])
            template = next(
                item
                for item in self.state.templates
                if item["template_key"] == params[1] and item["version"] == params[2]
            )
            template["verification_result"] = verification
            self.state.events.append(f"upgrade_state:{verification['upgrade_status']}")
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

    def rollback(self) -> None:
        self.state.rollbacks += 1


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


def _publish(monkeypatch, state: PublishState, *, session_id: str = "s1") -> dict:
    _install(monkeypatch, state)
    return service.publish_session(session_id=session_id, created_by="admin")


def test_publish_defaults_to_zero_samples_after_current_draft_replay(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState([_validation("replay", "success", "profile-current", created_at=1)])

    result = _publish(monkeypatch, state)

    assert result["verification_result"] == {
        "replay": True,
        "sample_profiles": [],
        "upgrade_status": "not_required",
    }
    assert state.insert_count == 1


def test_publish_rejects_sensitive_selector_literal_before_insert(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState([_validation("replay", "success", "profile-current", created_at=1)])
    secret_value = "publish-password-do-not-echo"
    state.draft["playbook_body"]["steps"] = [
        {
            "action": "fill",
            "selector": 'input[name="password"]',
            "value": secret_value,
        }
    ]

    with pytest.raises(ValueError, match=UNSAFE_PERSISTENCE_ERROR) as exc_info:
        _publish(monkeypatch, state)

    assert secret_value not in str(exc_info.value)
    assert state.insert_count == 0


def test_publish_rejects_nested_contract_secret_before_insert(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState([_validation("replay", "success", "profile-current", created_at=1)])
    secret_value = "publish-secret-do-not-echo"
    state.session["result_contract"] = {"metadata": {"secret": secret_value}}

    with pytest.raises(ValueError, match=UNSAFE_PERSISTENCE_ERROR) as exc_info:
        _publish(monkeypatch, state)

    assert secret_value not in str(exc_info.value)
    assert state.insert_count == 0


def test_published_login_template_contains_only_parameter_references(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState([_validation("replay", "success", "profile-current", created_at=1)])
    login_step = {
        "id": "login",
        "action": "login_if_needed",
        "username_selector": 'input[name="email"]',
        "password_selector": 'input[name="password"]',
        "submit_selector": "#login",
        "username_value_from": "params.login_username",
        "password_value_from": "params.login_password",
    }
    state.draft["playbook_body"].update(
        {
            "params_schema": {
                "required": ["biz_date", "login_username", "login_password"],
                "properties": {
                    "biz_date": {"type": "date", "format": "YYYY-MM-DD"},
                    "login_username": {"type": "string"},
                    "login_password": {"type": "string"},
                },
            },
            "steps": [login_step],
            "failure_mapping": {"risk_verification": "RISK_VERIFICATION"},
        }
    )
    state.session["result_contract"] = {
        "replay_steps": [
            {key: value for key, value in login_step.items() if key != "id"},
            {"action": "fill", "selector": "#search", "value": "电子发票"},
        ]
    }
    state.draft["generation_summary"]["result_contract_digest"] = json_payload_digest(
        state.session["result_contract"]
    )

    result = _publish(monkeypatch, state)

    published_login = result["playbook_body"]["steps"][0]
    assert published_login["username_value_from"] == "params.login_username"
    assert published_login["password_value_from"] == "params.login_password"
    assert "username_value" not in published_login
    assert "password_value" not in published_login
    assert result["result_contract"]["replay_steps"][1]["value"] == "电子发票"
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


@pytest.mark.parametrize("status", ["compiling", "cancelled"])
def test_publish_rejects_non_ready_terminal_or_inflight_session(
    monkeypatch, status: str
) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState([_validation("replay", "success", "profile-current", created_at=1)])
    state.session["status"] = status

    with pytest.raises(ValueError, match="模板尚未达到可发布状态"):
        _publish(monkeypatch, state)

    assert state.insert_count == 0


def test_publish_rejects_contract_changed_after_draft_compile(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState([_validation("replay", "success", "profile-current", created_at=1)])
    state.session["result_contract"] = {"title": "修正后的结果"}

    with pytest.raises(ValueError, match="结果契约已变更"):
        _publish(monkeypatch, state)

    assert state.insert_count == 0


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
        "upgrade_status": "not_required",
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

    upgrade_calls = 0

    def retry_upgrade(**_kwargs):
        nonlocal upgrade_calls
        upgrade_calls += 1
        state.events.append("upgrade_tasks")
        if upgrade_calls == 1:
            raise RuntimeError("raw upgrade details")
        return {
            "id": "upgrade-2",
            "status": "completed",
            "total_count": 3,
            "success_count": 3,
            "failure_count": 0,
        }

    monkeypatch.setattr(template_lifecycle_service, "upgrade_tasks", retry_upgrade)

    first = _publish(monkeypatch, state)
    stored_after_failure = dict(state.templates[-1]["verification_result"])
    second = _publish(monkeypatch, state)

    assert first["version"] == 2
    assert first["upgrade_status"] == "failed"
    assert first["upgrade_error"] == {
        "code": "TASK_UPGRADE_FAILED",
        "message": "task upgrade failed",
    }
    assert stored_after_failure["upgrade_status"] == "failed"
    assert stored_after_failure["upgrade_error"] == first["upgrade_error"]
    assert "raw upgrade details" not in json.dumps(first)
    assert second["version"] == 2
    assert second["upgrade_status"] == "completed"
    assert second["upgrade_batch"]["id"] == "upgrade-2"
    assert state.templates[-1]["verification_result"]["upgrade_status"] == "completed"
    assert upgrade_calls == 2
    assert state.insert_count == 1
    assert state.events.index("upgrade_state:failed") < state.events.index("unlock:orders")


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
        lambda **_kwargs: {
            "id": "upgrade-1",
            "status": "completed",
            "failure_count": 0,
        },
    )

    result = _publish(monkeypatch, state)

    assert result["upgrade_batch"] == {
        "id": "upgrade-1",
        "status": "completed",
        "failure_count": 0,
    }


def test_advisory_lock_covers_version_allocation_upgrade_and_status_persistence(monkeypatch) -> None:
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

    def upgrade(**_kwargs):
        state.events.append("upgrade_tasks")
        return {"id": "upgrade-1", "status": "completed", "failure_count": 0}

    monkeypatch.setattr(template_lifecycle_service, "upgrade_tasks", upgrade)

    _publish(monkeypatch, state)

    assert state.events.index("lock:orders") < state.events.index("allocate_version")
    assert state.events.index("allocate_version") < state.events.index("upgrade_tasks")
    assert state.events.index("upgrade_tasks") < state.events.index("upgrade_state:completed")
    assert state.events.index("upgrade_state:completed") < state.events.index("unlock:orders")


def test_advisory_lock_is_released_when_publish_gate_raises(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState([])

    with pytest.raises(ValueError, match="本账号重放尚未通过"):
        _publish(monkeypatch, state)

    assert state.events == ["lock:orders", "load_previous_published", "unlock:orders"]


def test_partial_upgrade_is_retried_and_then_completed_without_new_version(monkeypatch) -> None:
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
    calls = 0

    def upgrade(**_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return {
                "id": "batch-partial",
                "status": "partial_failed",
                "total_count": 3,
                "success_count": 2,
                "failure_count": 1,
            }
        return {
            "id": "batch-complete",
            "status": "completed",
            "total_count": 1,
            "success_count": 1,
            "failure_count": 0,
        }

    monkeypatch.setattr(template_lifecycle_service, "upgrade_tasks", upgrade)

    first = _publish(monkeypatch, state)
    second = _publish(monkeypatch, state)

    assert first["upgrade_status"] == "failed"
    assert first["upgrade_error"] == {
        "code": "TASK_UPGRADE_PARTIAL_FAILED",
        "message": "task upgrade partially failed",
    }
    assert first["upgrade_batch"] == {
        "id": "batch-partial",
        "status": "partial_failed",
        "total_count": 3,
        "success_count": 2,
        "failure_count": 1,
    }
    assert second["upgrade_status"] == "completed"
    assert second["upgrade_batch"]["id"] == "batch-complete"
    assert state.templates[-1]["verification_result"]["upgrade_status"] == "completed"
    assert calls == 2
    assert state.insert_count == 1


def test_repeated_partial_upgrade_remains_failed_and_retryable(monkeypatch) -> None:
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
    calls = 0

    def partial_upgrade(**_kwargs):
        nonlocal calls
        calls += 1
        return {
            "id": f"batch-partial-{calls}",
            "status": "partial_failed",
            "total_count": 1,
            "success_count": 0,
            "failure_count": 1,
        }

    monkeypatch.setattr(template_lifecycle_service, "upgrade_tasks", partial_upgrade)

    first = _publish(monkeypatch, state)
    second = _publish(monkeypatch, state)

    assert first["upgrade_status"] == second["upgrade_status"] == "failed"
    assert second["upgrade_error"]["code"] == "TASK_UPGRADE_PARTIAL_FAILED"
    assert second["upgrade_batch"]["id"] == "batch-partial-2"
    assert state.templates[-1]["verification_result"]["upgrade_status"] == "failed"
    assert calls == 2
    assert state.insert_count == 1


def test_new_session_cannot_publish_v3_while_v2_recovery_still_partial(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState([_validation("replay", "success", "profile-current", created_at=1)])
    state.templates.append(
        {
            "template_key": "orders",
            "version": 1,
            "status": "published",
            "parent_version": None,
            "verification_result": {"upgrade_status": "not_required"},
            "authoring_session_id": None,
        }
    )
    calls: list[tuple[int, int]] = []

    def partial_upgrade(**kwargs):
        calls.append((kwargs["from_version"], kwargs["to_version"]))
        return {
            "id": f"partial-{len(calls)}",
            "status": "partial_failed",
            "total_count": 1,
            "success_count": 0,
            "failure_count": 1,
        }

    monkeypatch.setattr(template_lifecycle_service, "upgrade_tasks", partial_upgrade)
    first = _publish(monkeypatch, state)
    assert first["version"] == 2
    assert first["upgrade_status"] == "failed"

    state.session = {
        "id": "s2",
        "status": "ready_to_publish",
        "result_contract": {},
        "browser_profile_reference": "profile-current",
        "template_key": None,
        "published_template_version": None,
    }
    state.validations = [_validation("replay", "success", "profile-current", created_at=2)]
    events_before = len(state.events)

    with pytest.raises(ValueError, match="前一模板版本任务升级尚未完成"):
        _publish(monkeypatch, state, session_id="s2")

    second_events = state.events[events_before:]
    assert calls == [(1, 2), (1, 2)]
    assert state.insert_count == 1
    assert [item["version"] for item in state.templates] == [1, 2]
    assert "load_previous_published" in second_events
    assert "allocate_version" not in second_events
    assert second_events[-1] == "unlock:orders"


def test_new_session_recovers_v2_before_creating_and_upgrading_unique_v3(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    state = PublishState([_validation("replay", "success", "profile-current", created_at=1)])
    state.templates.append(
        {
            "template_key": "orders",
            "version": 1,
            "status": "published",
            "parent_version": None,
            "verification_result": {"upgrade_status": "not_required"},
            "authoring_session_id": None,
        }
    )
    calls: list[tuple[int, int]] = []

    def upgrade(**kwargs):
        pair = (kwargs["from_version"], kwargs["to_version"])
        calls.append(pair)
        if len(calls) == 1:
            return {
                "id": "v2-partial",
                "status": "partial_failed",
                "total_count": 2,
                "success_count": 1,
                "failure_count": 1,
            }
        return {
            "id": f"complete-{len(calls)}",
            "status": "completed",
            "total_count": 1,
            "success_count": 1,
            "failure_count": 0,
        }

    monkeypatch.setattr(template_lifecycle_service, "upgrade_tasks", upgrade)
    first = _publish(monkeypatch, state)
    assert first["version"] == 2
    assert first["upgrade_status"] == "failed"

    state.session = {
        "id": "s2",
        "status": "ready_to_publish",
        "result_contract": {},
        "browser_profile_reference": "profile-current",
        "template_key": None,
        "published_template_version": None,
    }
    state.validations = [_validation("replay", "success", "profile-current", created_at=2)]
    events_before = len(state.events)

    result = _publish(monkeypatch, state, session_id="s2")

    second_events = state.events[events_before:]
    assert result["version"] == 3
    assert result["upgrade_status"] == "completed"
    assert calls == [(1, 2), (1, 2), (2, 3)]
    assert state.insert_count == 2
    assert [item["version"] for item in state.templates] == [1, 2, 3]
    assert state.templates[1]["verification_result"]["upgrade_status"] == "completed"
    assert second_events.index("load_previous_published") < second_events.index("allocate_version")
    assert second_events.count("insert_template") == 1
    assert second_events[-1] == "unlock:orders"
