-- Enterprise AI file workbench uploads, artifact metadata, and temporary download tokens.

ALTER TABLE public.enterprise_ai_artifact
    ADD COLUMN IF NOT EXISTS original_filename text DEFAULT ''::text NOT NULL,
    ADD COLUMN IF NOT EXISTS content_type text DEFAULT ''::text NOT NULL,
    ADD COLUMN IF NOT EXISTS size_bytes bigint DEFAULT 0 NOT NULL,
    ADD COLUMN IF NOT EXISTS checksum text DEFAULT ''::text NOT NULL,
    ADD COLUMN IF NOT EXISTS expires_at timestamptz;

CREATE TABLE IF NOT EXISTS public.enterprise_ai_uploaded_file (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    session_id uuid NOT NULL,
    company_id uuid NOT NULL,
    owner_user_id uuid,
    original_filename text NOT NULL,
    safe_filename text NOT NULL,
    content_type text DEFAULT ''::text NOT NULL,
    size_bytes bigint DEFAULT 0 NOT NULL,
    checksum text DEFAULT ''::text NOT NULL,
    storage_ref text DEFAULT ''::text NOT NULL,
    role_hint text DEFAULT 'unknown'::text NOT NULL,
    manifest jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamptz DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT enterprise_ai_uploaded_file_role_check CHECK (
        role_hint = ANY (ARRAY['source', 'template', 'unknown'])
    )
);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'enterprise_ai_uploaded_file_company_id_fkey') THEN
        ALTER TABLE ONLY public.enterprise_ai_uploaded_file
            ADD CONSTRAINT enterprise_ai_uploaded_file_company_id_fkey
            FOREIGN KEY (company_id) REFERENCES public.company(id) ON DELETE CASCADE;
    END IF;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'enterprise_ai_uploaded_file_session_company_fkey') THEN
        ALTER TABLE ONLY public.enterprise_ai_uploaded_file
            ADD CONSTRAINT enterprise_ai_uploaded_file_session_company_fkey
            FOREIGN KEY (session_id, company_id)
            REFERENCES public.enterprise_ai_session(id, company_id) ON DELETE CASCADE;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_uploaded_file_session
    ON public.enterprise_ai_uploaded_file (session_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_uploaded_file_company
    ON public.enterprise_ai_uploaded_file (company_id, created_at DESC);

CREATE TABLE IF NOT EXISTS public.enterprise_ai_artifact_download_token (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    artifact_id uuid NOT NULL REFERENCES public.enterprise_ai_artifact(id) ON DELETE CASCADE,
    token_hash text NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    created_at timestamptz DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_enterprise_ai_artifact_token_hash
    ON public.enterprise_ai_artifact_download_token (token_hash);

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_artifact_token_artifact
    ON public.enterprise_ai_artifact_download_token (artifact_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_artifact_token_expiry
    ON public.enterprise_ai_artifact_download_token (expires_at);
