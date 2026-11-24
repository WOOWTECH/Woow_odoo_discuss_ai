-- AI connections: a neutralized copy never calls a real AI backend. A database still on 18.0.1.x has no
-- connections yet (e.g. a production copy neutralized with a newer image before -u): odoo neutralize runs
-- every installed module's file in one cursor and stops at the first error, so the table is checked first.
DO $$
BEGIN
    IF to_regclass('woow_ai_connection') IS NOT NULL THEN
        UPDATE woow_ai_connection
           SET endpoint_url = NULL,
               api_key_secret = NULL,
               hermes_locked_confirmed = FALSE,
               active = FALSE;
    END IF;
END $$;

-- 18.0.1.8.1 backend columns kept on AI assistants for a rollback (upgraded databases only)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = current_schema() AND table_name = 'woow_ai_contact'
                  AND column_name = 'api_key_secret') THEN
        UPDATE woow_ai_contact SET api_key_secret = NULL WHERE api_key_secret IS NOT NULL;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = current_schema() AND table_name = 'woow_ai_contact'
                  AND column_name = 'endpoint_url') THEN
        UPDATE woow_ai_contact SET endpoint_url = NULL WHERE endpoint_url IS NOT NULL;
    END IF;
END $$;
