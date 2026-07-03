from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "auth" / "migrations" / "052_enterprise_ai_file_workbench.sql"


def test_file_workbench_migration_creates_upload_and_token_tables() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "CREATE TABLE IF NOT EXISTS public.enterprise_ai_uploaded_file" in sql
    assert "CREATE TABLE IF NOT EXISTS public.enterprise_ai_artifact_download_token" in sql
    assert "token_hash text NOT NULL" in sql
    assert "expires_at timestamptz NOT NULL" in sql
    assert "revoked_at timestamptz" in sql
    assert "CREATE UNIQUE INDEX IF NOT EXISTS idx_enterprise_ai_artifact_token_hash" in sql
    assert "CREATE INDEX IF NOT EXISTS idx_enterprise_ai_uploaded_file_session" in sql


def test_file_workbench_migration_enforces_uploaded_file_tenant_integrity() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "enterprise_ai_uploaded_file_company_id_fkey" in sql
    assert "ALTER TABLE ONLY public.enterprise_ai_uploaded_file" in sql
    assert "FOREIGN KEY (company_id) REFERENCES public.company(id) ON DELETE CASCADE" in sql
    assert "enterprise_ai_uploaded_file_session_company_fkey" in sql
    assert "FOREIGN KEY (session_id, company_id)" in sql
    assert "REFERENCES public.enterprise_ai_session(id, company_id) ON DELETE CASCADE" in sql
    assert "session_id uuid NOT NULL REFERENCES public.enterprise_ai_session(id)" not in sql


def test_file_workbench_migration_extends_artifacts_with_download_metadata() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "ALTER TABLE public.enterprise_ai_artifact" in sql
    assert "ADD COLUMN IF NOT EXISTS original_filename" in sql
    assert "ADD COLUMN IF NOT EXISTS content_type" in sql
    assert "ADD COLUMN IF NOT EXISTS size_bytes" in sql
    assert "ADD COLUMN IF NOT EXISTS checksum" in sql
    assert "ADD COLUMN IF NOT EXISTS expires_at" in sql
