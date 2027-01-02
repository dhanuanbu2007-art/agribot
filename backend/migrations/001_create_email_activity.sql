-- Additive migration for Centralized AI Email Agent activity tracking.
-- Does NOT modify, drop, or alter any existing vector/RAG tables (agricultural_documents, farmers).

CREATE TABLE IF NOT EXISTS email_activity (
    id UUID PRIMARY KEY,
    user_id TEXT NOT NULL,
    recipient_email TEXT NOT NULL,
    sender_email TEXT NOT NULL,
    subject TEXT NOT NULL,
    message_body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    provider TEXT NOT NULL DEFAULT 'resend',
    provider_message_id TEXT,
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    sent_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '10 minutes'),
    CONSTRAINT chk_email_activity_status CHECK (
        status IN ('pending', 'sending', 'sent', 'failed', 'cancelled', 'expired', 'delivered', 'bounced')
    )
);

CREATE INDEX IF NOT EXISTS idx_email_activity_user_created
    ON email_activity (user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_email_activity_status
    ON email_activity (status);

CREATE INDEX IF NOT EXISTS idx_email_activity_provider_msg
    ON email_activity (provider_message_id)
    WHERE provider_message_id IS NOT NULL;
