ALTER TABLE public.browser_handoff_sessions
    ADD COLUMN IF NOT EXISTS context_type varchar(32),
    ADD COLUMN IF NOT EXISTS context_id uuid;

UPDATE public.browser_handoff_sessions
SET context_type = 'sync_job',
    context_id = sync_job_id
WHERE context_type IS NULL
   OR context_id IS NULL;

ALTER TABLE public.browser_handoff_sessions
    ALTER COLUMN context_type SET DEFAULT 'sync_job',
    ALTER COLUMN context_type SET NOT NULL,
    ALTER COLUMN context_id SET NOT NULL,
    ALTER COLUMN sync_job_id DROP NOT NULL,
    ALTER COLUMN company_id DROP NOT NULL;

ALTER TABLE public.browser_handoff_sessions
    DROP CONSTRAINT IF EXISTS browser_handoff_sessions_context_type_check;

ALTER TABLE public.browser_handoff_sessions
    ADD CONSTRAINT browser_handoff_sessions_context_type_check
        CHECK (context_type IN ('sync_job', 'authoring_session'));

WITH ranked_open_sessions AS (
    SELECT
        id,
        row_number() OVER (
            PARTITION BY context_type, context_id
            ORDER BY created_at DESC, id DESC
        ) AS position
    FROM public.browser_handoff_sessions
    WHERE status IN ('pending', 'waiting_agent', 'active', 'resuming')
)
UPDATE public.browser_handoff_sessions AS sessions
SET status = 'cancelled',
    completed_at = COALESCE(sessions.completed_at, CURRENT_TIMESTAMP),
    updated_at = CURRENT_TIMESTAMP
FROM ranked_open_sessions
WHERE sessions.id = ranked_open_sessions.id
  AND ranked_open_sessions.position > 1;

CREATE INDEX IF NOT EXISTS idx_handoff_sessions_context
    ON public.browser_handoff_sessions (context_type, context_id);

CREATE UNIQUE INDEX IF NOT EXISTS idx_handoff_sessions_open_context
    ON public.browser_handoff_sessions (context_type, context_id)
    WHERE status IN ('pending', 'waiting_agent', 'active', 'resuming');
