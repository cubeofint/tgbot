"""Domain enums for ecosystem moderation."""
from __future__ import annotations

from enum import Enum


class PunishmentScope(str, Enum):
    """Where a punishment applies."""

    CHAT = "chat"
    GLOBAL = "global"
    ECOSYSTEM = "ecosystem"


class PunishmentType(str, Enum):
    MUTE = "mute"
    BAN = "ban"


class EcosystemRole(str, Enum):
    OWNER = "owner"
    ADMIN = "admin"


class AuditAction(str, Enum):
    MUTE = "mute"
    UNMUTE = "unmute"
    BAN = "ban"
    UNBAN = "unban"
    KICK = "kick"
    PROMOTE = "promote"
    DEMOTE = "demote"
    WARN = "warn"
    WARN_CLEAR = "warn_clear"
    SETTINGS = "settings"
    REPORT = "report"
    ROLE_GRANT = "role_grant"
    ROLE_REVOKE = "role_revoke"
    FILTER = "filter"
