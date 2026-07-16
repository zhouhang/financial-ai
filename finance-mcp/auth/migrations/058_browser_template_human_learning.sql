ALTER TABLE public.browser_template_authoring_sessions
    DROP CONSTRAINT IF EXISTS browser_template_authoring_sessions_status_check;

ALTER TABLE public.browser_template_authoring_sessions
    ADD CONSTRAINT browser_template_authoring_sessions_status_check CHECK (status IN (
        'clarifying', 'connecting_agent', 'exploring', 'waiting_agent',
        'paused', 'human_control', 'result_review', 'compiling',
        'draft_ready', 'validating', 'ready_to_publish', 'published',
        'failed', 'cancelled'
    ));

ALTER TABLE public.browser_template_authoring_sessions
    DROP CONSTRAINT IF EXISTS browser_template_authoring_sessions_control_actor_check;

ALTER TABLE public.browser_template_authoring_sessions
    ADD CONSTRAINT browser_template_authoring_sessions_control_actor_check
        CHECK (control_actor IN ('agent', 'admin', 'none'));

ALTER TABLE public.browser_template_authoring_sessions
    ADD COLUMN IF NOT EXISTS result_contract jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS result_confirmed_at timestamptz,
    ADD COLUMN IF NOT EXISTS published_template_version integer;

CREATE TABLE IF NOT EXISTS public.browser_template_authoring_traces (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    session_id uuid NOT NULL
        REFERENCES public.browser_template_authoring_sessions(id) ON DELETE CASCADE,
    sequence_no integer NOT NULL CHECK (sequence_no > 0),
    actor character varying(20) NOT NULL CHECK (actor IN ('agent', 'admin')),
    action character varying(64) NOT NULL,
    action_input jsonb NOT NULL DEFAULT '{}'::jsonb,
    selector_evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    before_state jsonb NOT NULL DEFAULT '{}'::jsonb,
    after_state jsonb NOT NULL DEFAULT '{}'::jsonb,
    outcome character varying(20) NOT NULL DEFAULT 'success'
        CHECK (outcome IN ('success', 'failed', 'excluded', 'review')),
    exclusion_reason character varying(128) NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (session_id, sequence_no)
);

CREATE INDEX IF NOT EXISTS idx_browser_authoring_traces_session
    ON public.browser_template_authoring_traces (session_id, sequence_no);

CREATE TABLE IF NOT EXISTS public.browser_template_authoring_drafts (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    session_id uuid NOT NULL
        REFERENCES public.browser_template_authoring_sessions(id) ON DELETE CASCADE,
    revision integer NOT NULL CHECK (revision > 0),
    playbook_body jsonb NOT NULL,
    generation_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (session_id, revision)
);

CREATE INDEX IF NOT EXISTS idx_browser_authoring_drafts_session
    ON public.browser_template_authoring_drafts (session_id, revision DESC);
