CREATE TABLE IF NOT EXISTS public.browser_collection_system_templates (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    template_key character varying(128) NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    platform_code character varying(64) NOT NULL,
    business_type character varying(64) NOT NULL,
    display_name character varying(255) NOT NULL,
    task_name_suffix character varying(128) NOT NULL,
    description text NOT NULL DEFAULT ''::text,
    playbook_body jsonb NOT NULL,
    credential_schema jsonb NOT NULL DEFAULT '{}'::jsonb,
    recommended_policy jsonb NOT NULL DEFAULT '{}'::jsonb,
    status character varying(20) NOT NULL DEFAULT 'draft'::character varying
        CHECK (status IN ('draft', 'published', 'deprecated')),
    change_summary text NOT NULL DEFAULT ''::text,
    verified_at timestamptz,
    verification_result jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (template_key, version)
);

CREATE INDEX IF NOT EXISTS idx_browser_system_templates_published
    ON public.browser_collection_system_templates (
        platform_code,
        business_type,
        display_name
    )
    WHERE status = 'published';

CREATE TABLE IF NOT EXISTS public.browser_collection_task_configs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    company_id uuid NOT NULL REFERENCES public.company(id) ON DELETE CASCADE,
    data_source_id uuid NOT NULL REFERENCES public.data_sources(id) ON DELETE CASCADE,
    source_type character varying(32) NOT NULL DEFAULT 'system_template'::character varying
        CHECK (source_type = 'system_template'),
    shop_name character varying(255) NOT NULL,
    shop_key character varying(255) NOT NULL,
    template_key character varying(128) NOT NULL,
    template_version integer NOT NULL CHECK (template_version > 0),
    template_snapshot jsonb NOT NULL,
    playbook_snapshot jsonb NOT NULL,
    policy_snapshot jsonb NOT NULL,
    handoff_channel_config_id uuid
        REFERENCES public.company_channel_configs(id) ON DELETE RESTRICT,
    handoff_owner jsonb NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key character varying(255) NOT NULL,
    created_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (company_id, data_source_id),
    UNIQUE (company_id, shop_key, template_key),
    UNIQUE (company_id, idempotency_key),
    FOREIGN KEY (template_key, template_version)
        REFERENCES public.browser_collection_system_templates(template_key, version)
        ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_browser_task_configs_template
    ON public.browser_collection_task_configs (template_key, template_version);

DROP TRIGGER IF EXISTS update_browser_system_templates_updated_at
    ON public.browser_collection_system_templates;
CREATE TRIGGER update_browser_system_templates_updated_at
    BEFORE UPDATE ON public.browser_collection_system_templates
    FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column();

DROP TRIGGER IF EXISTS update_browser_task_configs_updated_at
    ON public.browser_collection_task_configs;
CREATE TRIGGER update_browser_task_configs_updated_at
    BEFORE UPDATE ON public.browser_collection_task_configs
    FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column();
