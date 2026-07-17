from __future__ import annotations

import json

import pytest

from browser_playbook import authoring_publish_service as service


class FakeCursor:
    def __init__(self, validations: list[dict]) -> None:
        self.validations = validations
        self.query = ""
        self.params = None
        self.inserted_template: dict | None = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query, params=None) -> None:
        self.query = " ".join(str(query).split())
        self.params = params
        if self.query.startswith("INSERT INTO browser_collection_system_templates"):
            self.inserted_template = {
                "template_key": params[0],
                "version": params[1],
                "verification_result": json.loads(params[11]),
                "parent_version": params[12],
                "authoring_session_id": params[13],
                "status": "published",
            }

    def fetchone(self):
        if "FROM browser_template_authoring_sessions" in self.query:
            return {"id": "s1", "result_contract": {}}
        if "FROM browser_template_authoring_drafts" in self.query:
            return {
                "playbook_body": {
                    "playbook_id": "orders",
                    "title": "Orders",
                    "target": {"platform": "shop", "business_object": "order"},
                    "steps": [],
                },
                "generation_summary": {"source": "authoring"},
            }
        if "COALESCE(MAX(version),0)+1" in self.query:
            return {"next_version": 1}
        if self.query.startswith("INSERT INTO browser_collection_system_templates"):
            return self.inserted_template
        raise AssertionError(f"Unexpected fetchone query: {self.query}")

    def fetchall(self):
        if "FROM browser_template_authoring_validations" in self.query:
            return self.validations
        raise AssertionError(f"Unexpected fetchall query: {self.query}")


class FakeConn:
    def __init__(self, validations: list[dict]) -> None:
        self.cursor_instance = FakeCursor(validations)
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def cursor(self, **_kwargs):
        return self.cursor_instance

    def commit(self) -> None:
        self.committed = True


def _publish(monkeypatch, validations: list[dict]) -> dict:
    conn = FakeConn(validations)
    monkeypatch.setattr(service.auth_db, "get_conn", lambda: conn)
    monkeypatch.setattr(service.auth_db, "_normalize_record", lambda value: value)
    result = service.publish_session(session_id="s1", created_by="admin")
    assert conn.committed is True
    return result


def _validation(validation_type: str, status: str, profile: str) -> dict:
    return {
        "validation_type": validation_type,
        "browser_profile_reference": profile,
        "status": status,
        "result_summary": {},
    }


def test_publish_defaults_to_zero_samples_after_successful_replay(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)

    result = _publish(monkeypatch, [_validation("replay", "success", "profile-current")])

    assert result["verification_result"] == {"replay": True, "sample_profiles": []}


@pytest.mark.parametrize(
    "samples",
    [[], [_validation("sample", "success", "profile-a")]],
)
def test_publish_requires_two_distinct_samples_when_configured(monkeypatch, samples) -> None:
    monkeypatch.setenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", "2")

    with pytest.raises(ValueError, match="至少需要 2 个抽样 Profile 验证通过"):
        _publish(monkeypatch, [_validation("replay", "success", "profile-current"), *samples])


def test_publish_accepts_two_distinct_successful_samples_when_configured(monkeypatch) -> None:
    monkeypatch.setenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", "2")

    result = _publish(
        monkeypatch,
        [
            _validation("replay", "success", "profile-current"),
            _validation("sample", "success", "profile-b"),
            _validation("sample", "success", "profile-a"),
            _validation("sample", "success", "profile-a"),
        ],
    )

    assert result["verification_result"] == {
        "replay": True,
        "sample_profiles": ["profile-a", "profile-b"],
    }


@pytest.mark.parametrize(
    "replay_rows",
    [[], [_validation("replay", "failed", "profile-current")]],
)
def test_publish_always_rejects_missing_or_failed_replay(monkeypatch, replay_rows) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    validations = [
        *replay_rows,
        _validation("sample", "success", "profile-a"),
        _validation("sample", "success", "profile-b"),
    ]

    with pytest.raises(ValueError, match="本账号重放尚未通过"):
        _publish(monkeypatch, validations)
