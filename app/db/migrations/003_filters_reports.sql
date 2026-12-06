-- Chat filters, reports, and settings extensions.

ALTER TABLE chat_settings
    ADD COLUMN IF NOT EXISTS filter_links BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE chat_settings
    ADD COLUMN IF NOT EXISTS filter_stopwords BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE chat_settings
    ADD COLUMN IF NOT EXISTS stop_words TEXT[] NOT NULL DEFAULT '{}';

ALTER TABLE chat_settings
    ADD COLUMN IF NOT EXISTS reports_enabled BOOLEAN NOT NULL DEFAULT TRUE;

CREATE TABLE IF NOT EXISTS reports (
    id BIGSERIAL PRIMARY KEY,
    chat_id BIGINT NOT NULL,
    reporter_id BIGINT NOT NULL,
    target_id BIGINT NOT NULL,
    message_id BIGINT,
    reason TEXT,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'resolved', 'dismissed')),
    created_at BIGINT NOT NULL,
    resolved_by BIGINT,
    resolved_at BIGINT
);

CREATE INDEX IF NOT EXISTS idx_reports_chat_status
    ON reports (chat_id, status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_reports_target
    ON reports (target_id, created_at DESC);
