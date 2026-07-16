CREATE TABLE IF NOT EXISTS public.browser_template_authoring_sessions (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    mode character varying(20) NOT NULL DEFAULT 'create'
        CHECK (mode IN ('create', 'regenerate')),
    template_key character varying(128),
    base_template_version integer CHECK (base_template_version IS NULL OR base_template_version > 0),
    status character varying(32) NOT NULL DEFAULT 'clarifying'
        CHECK (status IN (
            'clarifying', 'connecting_agent', 'exploring', 'waiting_agent',
            'paused', 'failed', 'cancelled'
        )),
    natural_language_goal text NOT NULL,
    extracted_business_spec jsonb NOT NULL DEFAULT '{}'::jsonb,
    browser_agent_id character varying(255),
    browser_profile_reference character varying(512),
    provider_session_id character varying(255),
    control_actor character varying(20) NOT NULL DEFAULT 'agent'
        CHECK (control_actor IN ('agent', 'none')),
    current_error text NOT NULL DEFAULT ''::text,
    created_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at timestamptz NOT NULL DEFAULT (CURRENT_TIMESTAMP + interval '24 hours')
);

CREATE INDEX IF NOT EXISTS idx_browser_authoring_sessions_status
    ON public.browser_template_authoring_sessions (status, updated_at DESC);

CREATE TABLE IF NOT EXISTS public.browser_template_authoring_events (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    session_id uuid NOT NULL
        REFERENCES public.browser_template_authoring_sessions(id) ON DELETE CASCADE,
    sequence_no integer NOT NULL CHECK (sequence_no > 0),
    event_type character varying(64) NOT NULL,
    actor character varying(20) NOT NULL DEFAULT 'system'
        CHECK (actor IN ('admin', 'agent', 'browser_agent', 'system')),
    event_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (session_id, sequence_no)
);

CREATE INDEX IF NOT EXISTS idx_browser_authoring_events_session
    ON public.browser_template_authoring_events (session_id, sequence_no);

DROP TRIGGER IF EXISTS update_browser_template_authoring_sessions_updated_at
    ON public.browser_template_authoring_sessions;
CREATE TRIGGER update_browser_template_authoring_sessions_updated_at
    BEFORE UPDATE ON public.browser_template_authoring_sessions
    FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column();
