-- Migrate legacy users.is_banned / is_muted into punishments (single source of truth).

INSERT INTO punishments (
    user_id, chat_id, punishment_type, scope, until_ts, reason, active, created_by, created_at
)
SELECT
    u.user_id,
    NULL,
    'ban',
    'global',
    COALESCE(u.ban_timer, 0),
    'migrated_from_users',
    TRUE,
    u.user_id,
    COALESCE(u.registered_on, EXTRACT(EPOCH FROM NOW())::BIGINT)
FROM users u
WHERE u.is_banned = TRUE
  AND NOT EXISTS (
      SELECT 1 FROM punishments p
      WHERE p.user_id = u.user_id
        AND p.punishment_type = 'ban'
        AND p.scope IN ('global', 'ecosystem')
        AND p.active = TRUE
  );

INSERT INTO punishments (
    user_id, chat_id, punishment_type, scope, until_ts, reason, active, created_by, created_at
)
SELECT
    u.user_id,
    NULL,
    'mute',
    'global',
    COALESCE(u.mute_timer, 0),
    'migrated_from_users',
    TRUE,
    u.user_id,
    COALESCE(u.registered_on, EXTRACT(EPOCH FROM NOW())::BIGINT)
FROM users u
WHERE u.is_muted = TRUE
  AND COALESCE(u.mute_timer, 0) > EXTRACT(EPOCH FROM NOW())::BIGINT
  AND NOT EXISTS (
      SELECT 1 FROM punishments p
      WHERE p.user_id = u.user_id
        AND p.punishment_type = 'mute'
        AND p.scope IN ('global', 'ecosystem')
        AND p.active = TRUE
  );
