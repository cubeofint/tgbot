-- Ecosystem foundation: chats, settings, roles, scoped punishments, audit, warnings.

CREATE TABLE IF NOT EXISTS chats (
    chat_id BIGINT PRIMARY KEY,
    title TEXT,
    chat_type TEXT,
    registered_on BIGINT NOT NULL,
    updated_on BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_settings (
    chat_id BIGINT PRIMARY KEY REFERENCES chats(chat_id) ON DELETE CASCADE,
    captcha_enabled BOOLEAN,
    logs_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    warn_limit INTEGER NOT NULL DEFAULT 3,
    default_mute_seconds INTEGER NOT NULL DEFAULT 86400,
    updated_on BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS ecosystem_roles (
    user_id BIGINT PRIMARY KEY,
    role TEXT NOT NULL CHECK (role IN ('owner', 'admin')),
    granted_by BIGINT NOT NULL,
    granted_at BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS punishments (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    chat_id BIGINT,
    punishment_type TEXT NOT NULL CHECK (punishment_type IN ('mute', 'ban')),
    scope TEXT NOT NULL CHECK (scope IN ('chat', 'global', 'ecosystem')),
    until_ts BIGINT NOT NULL DEFAULT 0,
    reason TEXT,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_by BIGINT NOT NULL,
    created_at BIGINT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_punishments_active_user
    ON punishments (user_id, active)
    WHERE active = TRUE;

CREATE INDEX IF NOT EXISTS idx_punishments_chat_user
    ON punishments (chat_id, user_id, active)
    WHERE active = TRUE;

CREATE TABLE IF NOT EXISTS audit_log (
    id BIGSERIAL PRIMARY KEY,
    action TEXT NOT NULL,
    actor_id BIGINT NOT NULL,
    target_id BIGINT,
    chat_id BIGINT,
    scope TEXT,
    details TEXT,
    until_ts BIGINT,
    created_at BIGINT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_log_created
    ON audit_log (created_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_log_chat
    ON audit_log (chat_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_log_target
    ON audit_log (target_id, created_at DESC);

CREATE TABLE IF NOT EXISTS warnings (
    id BIGSERIAL PRIMARY KEY,
    chat_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    reason TEXT,
    created_by BIGINT NOT NULL,
    created_at BIGINT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE INDEX IF NOT EXISTS idx_warnings_chat_user
    ON warnings (chat_id, user_id, active)
    WHERE active = TRUE;
