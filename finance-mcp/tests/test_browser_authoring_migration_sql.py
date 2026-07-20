from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "auth" / "migrations" / "057_browser_template_authoring_foundation.sql"
RELIABILITY_MIGRATION = (
    ROOT / "auth" / "migrations" / "061_browser_template_authoring_reliability.sql"
)


def test_migration_defines_authoring_sessions_and_events() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS public.browser_template_authoring_sessions" in sql
    assert "mode IN ('create', 'regenerate')" in sql
    assert "status IN (" in sql
    assert "provider_session_id" in sql
    assert "browser_profile_reference" in sql
    assert "CREATE TABLE IF NOT EXISTS public.browser_template_authoring_events" in sql
    assert "UNIQUE (session_id, sequence_no)" in sql


def test_migration_does_not_store_plaintext_secrets() -> None:
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    session_table = sql.split(
        "create table if not exists public.browser_template_authoring_sessions", 1
    )[1].split(");", 1)[0]
    assert "password" not in session_table
    assert "cookie" not in session_table
    assert "api_key" not in session_table


def test_reliability_migration_adds_revision_and_cleanup_state() -> None:
    sql = RELIABILITY_MIGRATION.read_text(encoding="utf-8")
    assert "instruction_revision integer NOT NULL DEFAULT 1" in sql
    assert "agent_cleanup_confirmed boolean NOT NULL DEFAULT false" in sql
    assert "CHECK (instruction_revision > 0)" in sql
    assert "idx_browser_authoring_sessions_agent_recovery" in sql
