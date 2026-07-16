CREATE TABLE IF NOT EXISTS public.browser_template_health (
    template_key character varying(128) NOT NULL,
    template_version integer NOT NULL,
    status character varying(24) NOT NULL DEFAULT 'healthy'
        CHECK (status IN ('healthy', 'suspected_invalid', 'invalid', 'deprecated')),
    total_runs integer NOT NULL DEFAULT 0,
    page_changed_failures integer NOT NULL DEFAULT 0,
    consecutive_page_changed integer NOT NULL DEFAULT 0,
    last_failure_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
    last_success_at timestamptz,
    last_failure_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (template_key, template_version),
    FOREIGN KEY (template_key, template_version)
        REFERENCES public.browser_collection_system_templates(template_key, version) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS public.browser_template_lifecycle_batches (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    operation character varying(20) NOT NULL CHECK (operation IN ('upgrade', 'rollback')),
    template_key character varying(128) NOT NULL,
    from_version integer NOT NULL,
    to_version integer NOT NULL,
    status character varying(20) NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'completed', 'partial_failed', 'failed')),
    total_count integer NOT NULL DEFAULT 0,
    success_count integer NOT NULL DEFAULT 0,
    failure_count integer NOT NULL DEFAULT 0,
    initiated_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
    source_batch_id uuid REFERENCES public.browser_template_lifecycle_batches(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at timestamptz
);

CREATE TABLE IF NOT EXISTS public.browser_template_lifecycle_batch_items (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    batch_id uuid NOT NULL REFERENCES public.browser_template_lifecycle_batches(id) ON DELETE CASCADE,
    company_id uuid NOT NULL,
    data_source_id uuid NOT NULL,
    status character varying(20) NOT NULL CHECK (status IN ('success', 'failed')),
    before_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    after_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    error_message text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (batch_id, company_id, data_source_id)
);
