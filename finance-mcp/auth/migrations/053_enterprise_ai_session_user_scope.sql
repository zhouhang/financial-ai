-- Scope Enterprise AI chat sessions to the owning user, not just the company.
-- The old company/chat unique index allowed a reused chat_session_id to move
-- a session between users and made history queries naturally company-wide.

DROP INDEX IF EXISTS public.idx_enterprise_ai_session_chat;

CREATE UNIQUE INDEX IF NOT EXISTS idx_enterprise_ai_session_user_chat
    ON public.enterprise_ai_session (company_id, user_id, chat_session_id);

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_session_user_last_used
    ON public.enterprise_ai_session (company_id, user_id, status, last_used_at DESC);
