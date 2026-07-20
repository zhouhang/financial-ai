ALTER TABLE public.browser_template_authoring_sessions
    ADD COLUMN IF NOT EXISTS instruction_revision integer NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS agent_cleanup_confirmed boolean NOT NULL DEFAULT false;

ALTER TABLE public.browser_template_authoring_sessions
    DROP CONSTRAINT IF EXISTS browser_template_authoring_sessions_instruction_revision_check;

ALTER TABLE public.browser_template_authoring_sessions
    ADD CONSTRAINT browser_template_authoring_sessions_instruction_revision_check
        CHECK (instruction_revision > 0);

CREATE INDEX IF NOT EXISTS idx_browser_authoring_sessions_agent_recovery
    ON public.browser_template_authoring_sessions (
        browser_agent_id, agent_cleanup_confirmed, status, updated_at DESC
    );
