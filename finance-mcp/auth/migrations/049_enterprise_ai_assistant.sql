-- Enterprise AI Assistant V1 persistence and read-only analysis boundary.
-- Deployment must set enterprise_ai_private.context_secret.secret from
-- ENTERPRISE_AI_COMPANY_CONTEXT_SECRET after applying this migration.

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;

CREATE TABLE IF NOT EXISTS public.enterprise_ai_session (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    company_id uuid NOT NULL,
    user_id uuid,
    chat_session_id text NOT NULL,
    provider character varying(32) DEFAULT 'deepseek'::character varying NOT NULL,
    model character varying(128) NOT NULL,
    provider_session_id text DEFAULT ''::text NOT NULL,
    home_dir text NOT NULL,
    work_dir text NOT NULL,
    title text DEFAULT ''::text NOT NULL,
    session_summary text DEFAULT ''::text NOT NULL,
    status character varying(32) DEFAULT 'active'::character varying NOT NULL,
    session_secret_hash text DEFAULT ''::text NOT NULL,
    created_at timestamptz DEFAULT CURRENT_TIMESTAMP,
    last_used_at timestamptz DEFAULT CURRENT_TIMESTAMP,
    expires_at timestamptz,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL
);

ALTER TABLE public.enterprise_ai_session
    ADD COLUMN IF NOT EXISTS session_secret_hash text DEFAULT ''::text NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_enterprise_ai_session_chat
    ON public.enterprise_ai_session (company_id, chat_session_id);

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_session_company_last_used
    ON public.enterprise_ai_session (company_id, last_used_at DESC);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'enterprise_ai_session_company_id_fkey') THEN
        ALTER TABLE ONLY public.enterprise_ai_session
            ADD CONSTRAINT enterprise_ai_session_company_id_fkey
            FOREIGN KEY (company_id) REFERENCES public.company(id) ON DELETE CASCADE;
    END IF;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'enterprise_ai_session_id_company_id_key') THEN
        ALTER TABLE ONLY public.enterprise_ai_session
            ADD CONSTRAINT enterprise_ai_session_id_company_id_key
            UNIQUE (id, company_id);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.enterprise_ai_message (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES public.enterprise_ai_session(id) ON DELETE CASCADE,
    role character varying(32) NOT NULL,
    content text NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamptz DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT enterprise_ai_message_role_check CHECK (
        role = ANY (ARRAY['user', 'assistant', 'system'])
    )
);

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_message_session_created
    ON public.enterprise_ai_message (session_id, created_at);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'enterprise_ai_message_id_session_id_key') THEN
        ALTER TABLE ONLY public.enterprise_ai_message
            ADD CONSTRAINT enterprise_ai_message_id_session_id_key
            UNIQUE (id, session_id);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.enterprise_ai_run (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES public.enterprise_ai_session(id) ON DELETE CASCADE,
    user_message_id uuid,
    status character varying(32) DEFAULT 'running'::character varying NOT NULL,
    stage character varying(32) DEFAULT 'understanding'::character varying NOT NULL,
    started_at timestamptz DEFAULT CURRENT_TIMESTAMP,
    ended_at timestamptz,
    error_code text DEFAULT ''::text NOT NULL,
    error_message text DEFAULT ''::text NOT NULL,
    token_usage jsonb DEFAULT '{}'::jsonb NOT NULL,
    cost_estimate numeric,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL
);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'enterprise_ai_run_user_message_session_fkey') THEN
        ALTER TABLE ONLY public.enterprise_ai_run
            ADD CONSTRAINT enterprise_ai_run_user_message_session_fkey
            FOREIGN KEY (user_message_id, session_id)
            REFERENCES public.enterprise_ai_message(id, session_id) ON DELETE SET NULL (user_message_id);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_run_session_started
    ON public.enterprise_ai_run (session_id, started_at DESC);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'enterprise_ai_run_id_session_id_key') THEN
        ALTER TABLE ONLY public.enterprise_ai_run
            ADD CONSTRAINT enterprise_ai_run_id_session_id_key
            UNIQUE (id, session_id);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.enterprise_ai_artifact (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES public.enterprise_ai_session(id) ON DELETE CASCADE,
    run_id uuid REFERENCES public.enterprise_ai_run(id) ON DELETE SET NULL,
    artifact_type character varying(32) NOT NULL,
    storage_ref text DEFAULT ''::text NOT NULL,
    content_preview text DEFAULT ''::text NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamptz DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT enterprise_ai_artifact_type_check CHECK (
        artifact_type = ANY (ARRAY['script', 'sql', 'result_json', 'answer_md', 'trace', 'file'])
    )
);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'enterprise_ai_artifact_run_session_fkey') THEN
        ALTER TABLE ONLY public.enterprise_ai_artifact
            ADD CONSTRAINT enterprise_ai_artifact_run_session_fkey
            FOREIGN KEY (run_id, session_id)
            REFERENCES public.enterprise_ai_run(id, session_id) ON DELETE SET NULL (run_id);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_artifact_run_created
    ON public.enterprise_ai_artifact (run_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_artifact_session_created
    ON public.enterprise_ai_artifact (session_id, created_at DESC);

CREATE SCHEMA IF NOT EXISTS enterprise_ai_private;
REVOKE ALL ON SCHEMA enterprise_ai_private FROM PUBLIC;

CREATE TABLE IF NOT EXISTS enterprise_ai_private.context_secret (
    id boolean PRIMARY KEY DEFAULT true,
    secret text NOT NULL,
    updated_at timestamptz DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT enterprise_ai_context_secret_singleton CHECK (id)
);

REVOKE ALL ON TABLE enterprise_ai_private.context_secret FROM PUBLIC;

CREATE SCHEMA IF NOT EXISTS enterprise_ai;
REVOKE ALL ON SCHEMA enterprise_ai FROM PUBLIC;

DO $$
DECLARE
    can_manage_roles boolean := false;
    role_exists boolean := false;
BEGIN
    SELECT COALESCE(rolsuper OR rolcreaterole, false)
    INTO can_manage_roles
    FROM pg_roles
    WHERE rolname = current_user;
    can_manage_roles := COALESCE(can_manage_roles, false);

    SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'enterprise_ai_ro')
    INTO role_exists;

    IF role_exists AND can_manage_roles THEN
        EXECUTE 'ALTER ROLE enterprise_ai_ro LOGIN NOINHERIT';
    ELSIF NOT role_exists AND can_manage_roles THEN
        EXECUTE 'CREATE ROLE enterprise_ai_ro LOGIN NOINHERIT';
    ELSIF role_exists THEN
        RAISE NOTICE 'enterprise_ai_ro already exists; current user cannot alter role attributes';
    ELSE
        RAISE NOTICE 'enterprise_ai_ro does not exist and current user cannot create roles; run scripts/db/provision-enterprise-ai-ro.sql as a DBA before enabling enterprise AI';
    END IF;
END $$;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'enterprise_ai_ro') THEN
        BEGIN
            REVOKE ALL ON SCHEMA public FROM enterprise_ai_ro;
            REVOKE ALL ON ALL TABLES IN SCHEMA public FROM enterprise_ai_ro;
            REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM enterprise_ai_ro;
            GRANT USAGE ON SCHEMA enterprise_ai TO enterprise_ai_ro;
            ALTER ROLE enterprise_ai_ro SET search_path = enterprise_ai;
        EXCEPTION
            WHEN insufficient_privilege THEN
                RAISE NOTICE 'current user cannot fully provision enterprise_ai_ro privileges; run scripts/db/provision-enterprise-ai-ro.sql as a DBA';
        END;
    ELSE
        RAISE NOTICE 'enterprise_ai_ro privileges were not granted because the role does not exist';
    END IF;
END $$;

CREATE OR REPLACE FUNCTION enterprise_ai.current_company_id()
RETURNS uuid
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, enterprise_ai_private
AS $$
DECLARE
    raw_company_id text;
    provided_sig text;
    expected_sig text;
    signing_secret text;
BEGIN
    raw_company_id := current_setting('app.company_id', true);
    provided_sig := current_setting('app.company_id_sig', true);

    SELECT secret INTO signing_secret
    FROM enterprise_ai_private.context_secret
    WHERE id = true;

    IF raw_company_id IS NULL OR raw_company_id = '' OR signing_secret IS NULL THEN
        RETURN NULL;
    END IF;

    expected_sig := encode(public.hmac(raw_company_id, signing_secret, 'sha256'), 'hex');
    IF provided_sig IS DISTINCT FROM expected_sig THEN
        RETURN NULL;
    END IF;

    RETURN raw_company_id::uuid;
EXCEPTION
    WHEN invalid_text_representation THEN
        RETURN NULL;
END;
$$;

REVOKE ALL ON FUNCTION enterprise_ai.current_company_id() FROM PUBLIC;

CREATE OR REPLACE VIEW enterprise_ai.data_source_datasets
WITH (security_barrier = true) AS
SELECT
    id,
    data_source_id,
    dataset_code,
    dataset_name,
    resource_key,
    dataset_kind,
    origin_type,
    schema_summary,
    sync_strategy,
    status,
    is_enabled,
    health_status,
    last_sync_at,
    last_error_message,
    meta,
    schema_name,
    object_name,
    object_type,
    publish_status,
    business_domain,
    business_object_type,
    grain,
    search_text,
    updated_at
FROM public.data_source_datasets
WHERE company_id = enterprise_ai.current_company_id();

CREATE OR REPLACE VIEW enterprise_ai.dataset_collection_records
WITH (security_barrier = true) AS
SELECT
    id,
    dataset_id,
    dataset_code,
    resource_key,
    biz_date,
    item_key,
    item_key_values,
    payload,
    record_status,
    first_seen_at,
    latest_seen_at,
    updated_at
FROM public.dataset_collection_records
WHERE company_id = enterprise_ai.current_company_id();

CREATE OR REPLACE VIEW enterprise_ai.browser_collection_records
WITH (security_barrier = true) AS
SELECT
    id,
    dataset_id,
    dataset_code,
    resource_key,
    shop_id,
    playbook_id,
    biz_date,
    item_key,
    item_key_values,
    payload,
    record_status,
    captured_at,
    updated_at
FROM public.browser_collection_records
WHERE company_id = enterprise_ai.current_company_id();

CREATE OR REPLACE VIEW enterprise_ai.recon_period_rollup
WITH (security_barrier = true) AS
SELECT
    id,
    domain,
    plan_code,
    plan_name_snapshot,
    recon_type,
    biz_date,
    as_of_ts,
    receivable_amount_total,
    refund_amount_total,
    net_receivable_amount_total,
    settled_amount_total,
    normal_in_transit_amount_total,
    stuck_amount_total,
    net_deduction_total,
    net_deduction_rate,
    diff_amount_total,
    cohort_order_count,
    settled_order_count,
    normal_in_transit_count,
    stuck_order_count,
    matched_with_diff_count,
    source_only_count,
    target_only_count,
    payback_days_sum,
    payback_days_count,
    updated_at
FROM public.recon_period_rollup
WHERE company_id = enterprise_ai.current_company_id();

CREATE OR REPLACE VIEW enterprise_ai.canonical_recon_line
WITH (security_barrier = true) AS
SELECT
    id,
    domain,
    plan_code,
    plan_name_snapshot,
    recon_type,
    biz_date,
    order_no,
    channel,
    receivable_amount,
    settled_amount,
    refund_amount,
    left_amount,
    right_amount,
    diff_amount,
    pay_time,
    settle_time,
    finish_time,
    match_status,
    order_status,
    updated_at
FROM public.canonical_recon_line
WHERE company_id = enterprise_ai.current_company_id();

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'enterprise_ai_ro') THEN
        BEGIN
            GRANT SELECT ON ALL TABLES IN SCHEMA enterprise_ai TO enterprise_ai_ro;
            GRANT EXECUTE ON FUNCTION enterprise_ai.current_company_id() TO enterprise_ai_ro;
        EXCEPTION
            WHEN insufficient_privilege THEN
                RAISE NOTICE 'current user cannot grant enterprise_ai view privileges to enterprise_ai_ro; run scripts/db/provision-enterprise-ai-ro.sql as a DBA';
        END;
    ELSE
        RAISE NOTICE 'enterprise_ai_ro view grants were not applied because the role does not exist';
    END IF;
END $$;
