-- Baseline schema (idempotent) matching the original bot tables.

CREATE TABLE IF NOT EXISTS users (
    user_id BIGINT PRIMARY KEY,
    registered_on BIGINT NOT NULL,
    is_banned BOOLEAN DEFAULT FALSE,
    ban_timer BIGINT DEFAULT 0,
    is_muted BOOLEAN DEFAULT FALSE,
    mute_timer BIGINT DEFAULT 0
);

ALTER TABLE users ADD COLUMN IF NOT EXISTS ban_timer BIGINT DEFAULT 0;

CREATE TABLE IF NOT EXISTS antispam (
    user_id BIGINT PRIMARY KEY,
    last_checked_on BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS group_moderators (
    chat_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    promoted_by BIGINT NOT NULL,
    promoted_at BIGINT NOT NULL,
    PRIMARY KEY (chat_id, user_id)
);
