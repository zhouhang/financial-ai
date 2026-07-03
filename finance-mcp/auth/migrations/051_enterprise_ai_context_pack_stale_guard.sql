-- Ensure Enterprise AI context stale marking does not rewrite already-stale rows.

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
      AND pack_type = 'company_data_context'
      AND (expires_at IS NULL OR expires_at > CURRENT_TIMESTAMP);
END;
$$;
