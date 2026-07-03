from __future__ import annotations

from pathlib import Path


MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "auth"
    / "migrations"
    / "049_enterprise_ai_assistant.sql"
)


def _migration_sql() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def test_enterprise_ai_migration_creates_persistence_tables() -> None:
    sql = _migration_sql()

    assert "CREATE TABLE IF NOT EXISTS public.enterprise_ai_session" in sql
    assert "CREATE TABLE IF NOT EXISTS public.enterprise_ai_message" in sql
    assert "CREATE TABLE IF NOT EXISTS public.enterprise_ai_run" in sql
    assert "CREATE TABLE IF NOT EXISTS public.enterprise_ai_artifact" in sql


def test_enterprise_ai_migration_enforces_session_company_tenant_integrity() -> None:
    sql = _migration_sql()

    assert "enterprise_ai_session_company_id_fkey" in sql
    assert "ALTER TABLE ONLY public.enterprise_ai_session" in sql
    assert "FOREIGN KEY (company_id) REFERENCES public.company(id) ON DELETE CASCADE" in sql
    assert "enterprise_ai_session_id_company_id_key" in sql
    assert "UNIQUE (id, company_id)" in sql


def test_enterprise_ai_migration_enforces_artifact_run_session_integrity() -> None:
    sql = _migration_sql()

    assert "enterprise_ai_run_id_session_id_key" in sql
    assert "ALTER TABLE ONLY public.enterprise_ai_run" in sql
    assert "UNIQUE (id, session_id)" in sql
    assert "enterprise_ai_artifact_run_session_fkey" in sql
    assert "ALTER TABLE ONLY public.enterprise_ai_artifact" in sql
    assert "FOREIGN KEY (run_id, session_id)" in sql
    assert "REFERENCES public.enterprise_ai_run(id, session_id)" in sql
    assert "ON DELETE SET NULL (run_id)" in sql


def test_enterprise_ai_migration_enforces_run_user_message_session_integrity() -> None:
    sql = _migration_sql()

    assert "enterprise_ai_message_id_session_id_key" in sql
    assert "ALTER TABLE ONLY public.enterprise_ai_message" in sql
    assert "UNIQUE (id, session_id)" in sql
    assert "enterprise_ai_run_user_message_session_fkey" in sql
    assert "ALTER TABLE ONLY public.enterprise_ai_run" in sql
    assert "FOREIGN KEY (user_message_id, session_id)" in sql
    assert "REFERENCES public.enterprise_ai_message(id, session_id)" in sql
    assert "ON DELETE SET NULL (user_message_id)" in sql


def test_enterprise_ai_migration_creates_signed_readonly_boundary() -> None:
    sql = _migration_sql()

    assert "CREATE SCHEMA IF NOT EXISTS enterprise_ai" in sql
    assert "enterprise_ai.current_company_id()" in sql
    assert "enterprise_ai_private.context_secret" in sql
    assert "enterprise_ai_ro" in sql
    assert "security_barrier = true" in sql
    assert "GRANT SELECT ON ALL TABLES IN SCHEMA enterprise_ai" in sql
    assert "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM enterprise_ai_ro" in sql
    assert "ALTER ROLE enterprise_ai_ro SET search_path = enterprise_ai" in sql
    assert "provided_sig IS DISTINCT FROM expected_sig" in sql
    assert "WHERE company_id = enterprise_ai.current_company_id()" in sql


def test_enterprise_ai_migration_does_not_require_role_manager_privileges() -> None:
    sql = _migration_sql()

    assert "can_manage_roles" in sql
    assert "RAISE NOTICE 'enterprise_ai_ro does not exist" in sql
    assert "CREATE ROLE enterprise_ai_ro LOGIN NOINHERIT" in sql


def test_enterprise_ai_readonly_role_provisioning_script_exists() -> None:
    script = (
        Path(__file__).resolve().parents[2]
        / "scripts"
        / "db"
        / "provision-enterprise-ai-ro.sql"
    ).read_text(encoding="utf-8")

    assert "CREATE ROLE enterprise_ai_ro LOGIN NOINHERIT" in script
    assert "ALTER ROLE enterprise_ai_ro PASSWORD" in script
    assert "GRANT SELECT ON ALL TABLES IN SCHEMA enterprise_ai TO enterprise_ai_ro" in script
    assert "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM enterprise_ai_ro" in script
