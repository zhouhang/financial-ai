-- Enterprise AI company data context cache.

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

CREATE TABLE IF NOT EXISTS public.enterprise_ai_context_packs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    company_id uuid NOT NULL,
    pack_type text DEFAULT 'company_data_context'::text NOT NULL,
    status text DEFAULT 'ready'::text NOT NULL,
    pack_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    pack_markdown text DEFAULT ''::text NOT NULL,
    source_hash text DEFAULT ''::text NOT NULL,
    generated_at timestamptz DEFAULT CURRENT_TIMESTAMP NOT NULL,
    expires_at timestamptz,
    error_message text DEFAULT ''::text NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamptz DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamptz DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT enterprise_ai_context_packs_type_check CHECK (
        pack_type = 'company_data_context'
    ),
    CONSTRAINT enterprise_ai_context_packs_status_check CHECK (
        status = ANY (ARRAY['ready', 'failed'])
    ),
    UNIQUE (company_id, pack_type)
);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'enterprise_ai_context_packs_company_id_fkey') THEN
        ALTER TABLE ONLY public.enterprise_ai_context_packs
            ADD CONSTRAINT enterprise_ai_context_packs_company_id_fkey
            FOREIGN KEY (company_id) REFERENCES public.company(id) ON DELETE CASCADE;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_context_packs_company_status
    ON public.enterprise_ai_context_packs (company_id, pack_type, status, expires_at);

DROP TRIGGER IF EXISTS update_enterprise_ai_context_packs_updated_at
    ON public.enterprise_ai_context_packs;
CREATE TRIGGER update_enterprise_ai_context_packs_updated_at
    BEFORE UPDATE ON public.enterprise_ai_context_packs
    FOR EACH ROW
    EXECUTE FUNCTION public.update_updated_at_column();

CREATE OR REPLACE FUNCTION public.mark_enterprise_ai_context_pack_stale_for_company(
    affected_company_id uuid,
    invalidation_reason text DEFAULT 'application'
)
RETURNS void
LANGUAGE plpgsql
AS $$
BEGIN
    IF affected_company_id IS NULL THEN
        RETURN;
    END IF;

    UPDATE public.enterprise_ai_context_packs
    SET
        expires_at = LEAST(COALESCE(expires_at, CURRENT_TIMESTAMP), CURRENT_TIMESTAMP),
        metadata = COALESCE(metadata, '{}'::jsonb) || jsonb_build_object(
            'invalidated_at', CURRENT_TIMESTAMP,
            'invalidated_by', COALESCE(invalidation_reason, 'application')
        ),
        updated_at = CURRENT_TIMESTAMP
    WHERE company_id = affected_company_id
      AND pack_type = 'company_data_context';
END;
$$;

CREATE OR REPLACE FUNCTION public.mark_enterprise_ai_context_pack_stale()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    affected_company_id uuid;
BEGIN
    IF TG_OP = 'DELETE' THEN
        affected_company_id := OLD.company_id;
    ELSE
        affected_company_id := NEW.company_id;
    END IF;

    IF affected_company_id IS NOT NULL THEN
        PERFORM public.mark_enterprise_ai_context_pack_stale_for_company(
            affected_company_id,
            TG_TABLE_NAME
        );
    END IF;

    IF TG_OP = 'UPDATE' THEN
        IF OLD.company_id IS DISTINCT FROM NEW.company_id THEN
            PERFORM public.mark_enterprise_ai_context_pack_stale_for_company(
                OLD.company_id,
                TG_TABLE_NAME
            );
        END IF;
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_enterprise_ai_context_pack_stale_datasets
    ON public.data_source_datasets;
CREATE TRIGGER trg_enterprise_ai_context_pack_stale_datasets
    AFTER INSERT OR UPDATE OR DELETE ON public.data_source_datasets
    FOR EACH ROW
    EXECUTE FUNCTION public.mark_enterprise_ai_context_pack_stale();

DROP TRIGGER IF EXISTS trg_enterprise_ai_context_pack_stale_sources
    ON public.data_sources;
CREATE TRIGGER trg_enterprise_ai_context_pack_stale_sources
    AFTER INSERT OR UPDATE OR DELETE ON public.data_sources
    FOR EACH ROW
    EXECUTE FUNCTION public.mark_enterprise_ai_context_pack_stale();

DROP TRIGGER IF EXISTS trg_enterprise_ai_context_pack_stale_bindings
    ON public.dataset_bindings;
CREATE TRIGGER trg_enterprise_ai_context_pack_stale_bindings
    AFTER INSERT OR UPDATE OR DELETE ON public.dataset_bindings
    FOR EACH ROW
    EXECUTE FUNCTION public.mark_enterprise_ai_context_pack_stale();

DROP TRIGGER IF EXISTS trg_enterprise_ai_context_pack_stale_rollup
    ON public.recon_period_rollup;
CREATE TRIGGER trg_enterprise_ai_context_pack_stale_rollup
    AFTER INSERT OR UPDATE OR DELETE ON public.recon_period_rollup
    FOR EACH ROW
    EXECUTE FUNCTION public.mark_enterprise_ai_context_pack_stale();
