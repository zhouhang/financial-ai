from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "auth" / "migrations" / "050_enterprise_ai_context_packs.sql"
STALE_GUARD_MIGRATION = ROOT / "auth" / "migrations" / "051_enterprise_ai_context_pack_stale_guard.sql"


def _migration_sql() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def test_context_pack_migration_creates_cache_table_and_unique_key() -> None:
    sql = _migration_sql()

    assert "CREATE TABLE IF NOT EXISTS public.enterprise_ai_context_packs" in sql
    assert "pack_type text" in sql
    assert "pack_json jsonb" in sql
    assert "pack_markdown text" in sql
    assert "source_hash text" in sql
    assert "UNIQUE (company_id, pack_type)" in sql
    assert "status = ANY (ARRAY['ready', 'failed'])" in sql
    assert "'refreshing'" not in sql


def test_context_pack_migration_enforces_company_tenant_integrity() -> None:
    sql = _migration_sql()

    assert "enterprise_ai_context_packs_company_id_fkey" in sql
    assert "ALTER TABLE ONLY public.enterprise_ai_context_packs" in sql
    assert "FOREIGN KEY (company_id) REFERENCES public.company(id) ON DELETE CASCADE" in sql


def test_context_pack_migration_marks_pack_stale_from_metadata_changes() -> None:
    sql = _migration_sql()

    assert "mark_enterprise_ai_context_pack_stale" in sql
    assert "trg_enterprise_ai_context_pack_stale_datasets" in sql
    assert "trg_enterprise_ai_context_pack_stale_sources" in sql
    assert "trg_enterprise_ai_context_pack_stale_bindings" in sql
    assert "trg_enterprise_ai_context_pack_stale_rollup" in sql
    assert "dataset_collection_records" not in sql
    assert "browser_collection_records" not in sql
    assert "mark_enterprise_ai_context_pack_stale_for_company" in sql


def test_context_pack_migration_marks_old_company_stale_when_company_id_changes() -> None:
    sql = _migration_sql()

    assert "TG_OP = 'UPDATE'" in sql
    assert "OLD.company_id IS DISTINCT FROM NEW.company_id" in sql
    assert "OLD.company_id" in sql
    assert "mark_enterprise_ai_context_pack_stale_for_company" in sql


def test_context_pack_stale_guard_migration_updates_existing_function() -> None:
    sql = STALE_GUARD_MIGRATION.read_text(encoding="utf-8")

    assert "CREATE OR REPLACE FUNCTION public.mark_enterprise_ai_context_pack_stale_for_company" in sql
    assert "expires_at IS NULL OR expires_at > CURRENT_TIMESTAMP" in sql
    assert "AND (expires_at IS NULL OR expires_at > CURRENT_TIMESTAMP)" in sql
