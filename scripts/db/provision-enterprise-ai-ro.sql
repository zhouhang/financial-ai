-- Provision the Enterprise AI readonly database role.
--
-- Run this as a PostgreSQL DBA / role manager before enabling
-- enterprise_ai_assistant with ENTERPRISE_AI_DATABASE_URL.
--
-- Usage:
--   psql "$ADMIN_DATABASE_URL" \
--     -v enterprise_ai_ro_password="'replace-with-long-random-password'" \
--     -f scripts/db/provision-enterprise-ai-ro.sql

\set ON_ERROR_STOP on

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'enterprise_ai_ro') THEN
        CREATE ROLE enterprise_ai_ro LOGIN NOINHERIT;
    ELSE
        ALTER ROLE enterprise_ai_ro LOGIN NOINHERIT;
    END IF;
END $$;

ALTER ROLE enterprise_ai_ro PASSWORD :enterprise_ai_ro_password;
ALTER ROLE enterprise_ai_ro SET search_path = enterprise_ai;

REVOKE ALL ON SCHEMA public FROM enterprise_ai_ro;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM enterprise_ai_ro;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM enterprise_ai_ro;
REVOKE ALL ON SCHEMA enterprise_ai_private FROM enterprise_ai_ro;
REVOKE ALL ON TABLE enterprise_ai_private.context_secret FROM enterprise_ai_ro;

GRANT USAGE ON SCHEMA enterprise_ai TO enterprise_ai_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA enterprise_ai TO enterprise_ai_ro;
GRANT EXECUTE ON FUNCTION enterprise_ai.current_company_id() TO enterprise_ai_ro;
