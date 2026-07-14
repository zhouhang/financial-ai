from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "auth" / "migrations" / "056_browser_collection_system_templates.sql"


def test_migration_defines_templates_and_task_configs() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "CREATE TABLE IF NOT EXISTS public.browser_collection_system_templates" in sql
    assert "UNIQUE (template_key, version)" in sql
    assert "status IN ('draft', 'published', 'deprecated')" in sql
    assert "CREATE TABLE IF NOT EXISTS public.browser_collection_task_configs" in sql
    assert "UNIQUE (company_id, data_source_id)" in sql
    assert "UNIQUE (company_id, shop_key, template_key)" in sql
    for column in (
        "template_snapshot",
        "playbook_snapshot",
        "policy_snapshot",
        "handoff_channel_config_id",
        "handoff_owner",
        "idempotency_key",
    ):
        assert column in sql


def test_task_config_has_no_plaintext_credential_columns() -> None:
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    table = sql.split(
        "create table if not exists public.browser_collection_task_configs", 1
    )[1].split(");", 1)[0]

    assert "password" not in table
    assert "credential_username" not in table
