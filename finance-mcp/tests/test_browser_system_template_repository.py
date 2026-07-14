from browser_playbook import system_template_repository as repository


class FakeCursor:
    def __init__(self, rows: list[dict]):
        self.rows = list(rows)

    def execute(self, _sql, _params=()):
        return None

    def fetchall(self):
        return list(self.rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeConnection:
    def __init__(self, rows: list[dict]):
        self.rows = rows

    def cursor(self, **_kwargs):
        return FakeCursor(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_list_published_templates_reads_repository_rows(monkeypatch) -> None:
    rows = [
        {
            "template_key": "pdd.order",
            "version": 1,
            "status": "published",
            "playbook_body": {"steps": []},
        }
    ]
    monkeypatch.setattr(repository.auth_db, "get_conn", lambda: FakeConnection(rows))

    assert repository.list_published_templates() == rows


def test_get_task_handoff_returns_empty_for_legacy_source(monkeypatch) -> None:
    monkeypatch.setattr(repository.auth_db, "get_conn", lambda: FakeConnection([]))

    assert repository.get_task_handoff(company_id="company-1", data_source_id="legacy") == {}


def test_get_task_handoff_returns_safe_snapshot(monkeypatch) -> None:
    rows = [
        {
            "handoff_channel_config_id": "channel-1",
            "handoff_owner": {
                "identifier": "user-1",
                "display_name": "张三",
                "provider": "dingtalk_dws",
            },
        }
    ]
    monkeypatch.setattr(repository.auth_db, "get_conn", lambda: FakeConnection(rows))

    assert repository.get_task_handoff(
        company_id="company-1", data_source_id="source-1"
    ) == {
        "handoff_channel_config_id": "channel-1",
        "handoff_owner": rows[0]["handoff_owner"],
    }
