-- Discuss AI (woow_ai_contact), contract v1 "neutralize": a neutralized copy never calls a real AI backend
-- and takes no push from one. odoo neutralize runs every installed module's file in one cursor and stops at the
-- first error, so every table and column is checked first: a database still on 18.0.1.x has no AI connections
-- yet (e.g. a production copy neutralized with a newer image before -u). The on/off switches of the
-- assistants (Direct Chats in Discuss) are kept: inactive connections without URL and key stop every call.
DO $$
BEGIN
    IF to_regclass('woow_ai_connection') IS NOT NULL THEN
        UPDATE woow_ai_connection
           SET endpoint_url = NULL,
               active = FALSE;
        IF EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = current_schema() AND table_name = 'woow_ai_connection'
                      AND column_name = 'api_key_secret') THEN
            UPDATE woow_ai_connection SET api_key_secret = NULL WHERE api_key_secret IS NOT NULL;
        END IF;
        IF EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = current_schema() AND table_name = 'woow_ai_connection'
                      AND column_name = 'customer_safe') THEN
            UPDATE woow_ai_connection SET customer_safe = (backend_type = 'openai');
        END IF;
    END IF;
END $$;

-- AI assistants: the push keys (a backend of the copy cannot post as an assistant)
DO $$
BEGIN
    IF to_regclass('woow_ai_contact') IS NOT NULL
       AND EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = current_schema() AND table_name = 'woow_ai_contact'
                      AND column_name = 'push_key_hash') THEN
        UPDATE woow_ai_contact
           SET push_key_hash = NULL,
               push_key_hint = NULL
         WHERE push_key_hash IS NOT NULL OR push_key_hint IS NOT NULL;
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
