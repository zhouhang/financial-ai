ALTER TABLE public.users DROP CONSTRAINT IF EXISTS users_role_check;
ALTER TABLE public.users ADD CONSTRAINT users_role_check
    CHECK (role IN ('super_admin', 'admin', 'owner', 'manager', 'member'));

CREATE TABLE IF NOT EXISTS public.browser_template_authoring_validations (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES public.browser_template_authoring_sessions(id) ON DELETE CASCADE,
    validation_type character varying(20) NOT NULL CHECK (validation_type IN ('replay', 'sample')),
    browser_profile_reference character varying(512) NOT NULL,
    status character varying(20) NOT NULL CHECK (status IN ('running', 'success', 'failed')),
    result_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
    failed_step_id character varying(255) NOT NULL DEFAULT '',
    error_message text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at timestamptz
);

CREATE INDEX IF NOT EXISTS idx_browser_authoring_validations_session
    ON public.browser_template_authoring_validations (session_id, validation_type, created_at DESC);

ALTER TABLE public.browser_collection_system_templates
    ADD COLUMN IF NOT EXISTS parent_version integer,
    ADD COLUMN IF NOT EXISTS authoring_session_id uuid
        REFERENCES public.browser_template_authoring_sessions(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS result_contract jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS generation_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS created_by uuid REFERENCES public.users(id) ON DELETE SET NULL;
