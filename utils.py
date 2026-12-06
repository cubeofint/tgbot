"""Utility functions and text-based command parsing."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Optional, Tuple

from app.domain.types import PunishmentScope

# Legacy /command names from Telegram «Start» button etc.
# Moderation slash commands map to reply phrases (args are not supported).
SLASH_ALIASES = {
    "start": "старт",
    "cmds": "помощь",
    "help": "помощь",
    "me": "моя статистика",
    "stats": "статистика",
    "admin": "админ",
    "botstats": "стат бот",
    "mute": "мут",
    "unmute": "размут",
    "ban": "бан",
    "unban": "разбан",
    "kick": "кик",
    "mcstatus": "статус серверов",
    "servers": "статус серверов",
}

DURATION_DAY_ALIASES = frozenset({"сутки", "суток", "день", "дня", "1d", "1д"})
DURATION_MONTH_ALIASES = frozenset({"месяц", "месяца", "30d", "30д"})
DURATION_MINUTE_ALIASES = frozenset({"минута", "минуту", "мин", "minute"})

UNMUTE_ALIASES = frozenset({"размут", "размутить", "анмут", "unmute"})
BAN_ALIASES = frozenset({"бан", "ban"})
UNBAN_ALIASES = frozenset({"разбан", "разбанить", "unban"})
KICK_ALIASES = frozenset({"кик", "кикнуть", "kick", "выгнать"})
PROMOTE_ALIASES = frozenset({"повысь", "повысить", "promote"})
DEMOTE_ALIASES = frozenset({"понизить", "снизить", "demote", "разжаловать"})

WARN_ALIASES = frozenset({"варн", "пред", "предупреждение", "warn"})
WARN_CLEAR_ALIASES = frozenset(
    {
        "снять варны",
        "снять варн",
        "варны снять",
        "очистить варны",
        "unwarn",
        "clearwarns",
    }
)

# Multi-word scope tokens first (longer match wins).
SCOPE_TOKEN_MAP: tuple[tuple[str, PunishmentScope], ...] = (
    ("экосистема", PunishmentScope.ECOSYSTEM),
    ("экосистеме", PunishmentScope.ECOSYSTEM),
    ("ecosystem", PunishmentScope.ECOSYSTEM),
    ("глобально", PunishmentScope.GLOBAL),
    ("global", PunishmentScope.GLOBAL),
    ("везде", PunishmentScope.GLOBAL),
    ("чат", PunishmentScope.CHAT),
    ("chat", PunishmentScope.CHAT),
)

ECO_ADMIN_GRANT = frozenset(
    {
        "админ экосистемы",
        "назначить админа",
        "админ экосистема",
        "ecosystem admin",
    }
)
ECO_ADMIN_REVOKE = frozenset(
    {
        "снять админа экосистемы",
        "снять админа",
        "убрать админа экосистемы",
        "revoke admin",
    }
)

REPORT_ALIASES = frozenset({"репорт", "жалоба", "report"})

# Keep old names as aliases for imports/tests.
MUTE_DAY_ALIASES = DURATION_DAY_ALIASES
MUTE_MONTH_ALIASES = DURATION_MONTH_ALIASES
MUTE_MINUTE_ALIASES = DURATION_MINUTE_ALIASES


def mute_until_after_days(days: int) -> int:
    """Return unix timestamp when a mute of `days` full days should end."""
    return int((datetime.now() + timedelta(days=days)).timestamp())


def normalize_message_text(text: str, bot_username: Optional[str] = None) -> str:
    """Lowercase, strip, remove @bot mention, map /command to text trigger."""
    raw = text.strip()
    if raw.startswith("/"):
        cmd = raw[1:].split("@")[0].split()[0].lower()
        mapped = SLASH_ALIASES.get(cmd)
        if mapped:
            return mapped
        return cmd

    t = raw.lower()
    if bot_username:
        t = re.sub(
            rf"@{re.escape(bot_username)}\b", "", t, flags=re.IGNORECASE
        ).strip()
    return t


def parse_duration(duration: str) -> Optional[int]:
    """Parse duration string (10m, 10d) to unix timestamp."""
    duration = duration.lower().strip()

    match = re.match(r"^(\d+)([md])$", duration)
    if not match:
        return None

    amount, unit = match.groups()
    amount = int(amount)

    if unit == "m":
        future = datetime.now() + timedelta(minutes=amount)
    elif unit == "d":
        future = datetime.now() + timedelta(days=amount)
    else:
        return None

    return int(future.timestamp())


def extract_scope(text: str) -> tuple[str, PunishmentScope]:
    """
    Pull scope token out of moderation text.
    «бан экосистема сутки» → («бан сутки», ECOSYSTEM)
    """
    t = text.strip().lower()
    for token, scope in SCOPE_TOKEN_MAP:
        pattern = rf"(?:^|\s){re.escape(token)}(?:\s|$)"
        if re.search(pattern, t):
            rest = re.sub(pattern, " ", t).strip()
            rest = re.sub(r"\s+", " ", rest)
            return rest, scope
    return t, PunishmentScope.CHAT


def parse_timed_prefix(
    prefix: str, text: str
) -> Optional[Tuple[str, int]]:
    """
    Parse «{prefix} сутки» / «{prefix} 10m» / «{prefix} 5 минут».
    Returns ("days", day_count) or ("until", unix_ts).
    """
    t = text.strip().lower()
    if not t.startswith(prefix):
        return None

    rest = t[len(prefix) :].strip()
    if not rest:
        return None

    first = rest.split()[0]
    if first in DURATION_DAY_ALIASES:
        return ("days", 1)
    if first in DURATION_MONTH_ALIASES:
        return ("days", 30)

    if rest in {"минута", "минуту"} or (
        len(rest.split()) >= 1 and rest.split()[0] in DURATION_MINUTE_ALIASES
    ):
        until = parse_duration("1m")
        return ("until", until) if until is not None else None

    match_min = re.match(r"^(\d+)\s*(минут|минуты|минуту|мин)$", rest)
    if match_min:
        until = parse_duration(f"{match_min.group(1)}m")
        return ("until", until) if until is not None else None

    match_suffix = re.match(r"^(\d+)([md])$", rest)
    if match_suffix:
        until = parse_duration(match_suffix.group(1) + match_suffix.group(2))
        return ("until", until) if until is not None else None

    return None


def parse_promote_action(text: str) -> Optional[str]:
    """promote | demote | None (chat moderators)."""
    t = text.strip().lower()
    if t in PROMOTE_ALIASES:
        return "promote"
    if t in DEMOTE_ALIASES:
        return "demote"
    return None


def parse_ecosystem_admin_action(text: str) -> Optional[str]:
    """grant | revoke | None for ecosystem admin role."""
    t = text.strip().lower()
    if t in ECO_ADMIN_GRANT:
        return "grant"
    if t in ECO_ADMIN_REVOKE:
        return "revoke"
    return None


def parse_warn_action(text: str) -> Optional[Tuple[str, Optional[str]]]:
    """Returns ("warn", reason|None) or ("clear", None)."""
    t = text.strip().lower()
    if t in WARN_CLEAR_ALIASES:
        return ("clear", None)

    for alias in sorted(WARN_ALIASES, key=len, reverse=True):
        if t == alias:
            return ("warn", None)
        prefix = alias + " "
        if t.startswith(prefix):
            reason = t[len(alias) :].strip()
            return ("warn", reason or None)
    return None


def parse_report_action(text: str) -> Optional[Tuple[str, Optional[str]]]:
    """Parse user report reply. Returns ("report", reason|None) or None."""
    t = text.strip().lower()
    # Staff queue commands are handled separately.
    if parse_report_mod_action(t) is not None:
        return None
    for alias in sorted(REPORT_ALIASES, key=len, reverse=True):
        if t == alias:
            return ("report", None)
        prefix = alias + " "
        if t.startswith(prefix):
            reason = t[len(alias) :].strip()
            return ("report", reason or None)
    return None


def parse_report_mod_action(text: str) -> Optional[Tuple[str, Optional[int]]]:
    """
    Moderator report queue.
    Returns ("list", None) | ("resolve", id) | ("dismiss", id).
    """
    t = text.strip().lower()
    if t in {"репорты", "жалобы", "reports", "очередь репортов"}:
        return ("list", None)

    m_resolve = re.match(
        r"^(?:репорт|report)\s+(?:закрыть|ok|реш[её]н|resolve)\s+#?(\d+)$",
        t,
    )
    if m_resolve:
        return ("resolve", int(m_resolve.group(1)))

    m_dismiss = re.match(
        r"^(?:репорт|report)\s+(?:отклонить|dismiss)\s+#?(\d+)$",
        t,
    )
    if m_dismiss:
        return ("dismiss", int(m_dismiss.group(1)))

    return None


def parse_moderation_reply_action(
    text: str,
) -> Optional[Tuple[str, Optional[int], PunishmentScope]]:
    """
    Parse moderation reply text.
    Returns (action, extra, scope).
    """
    rest, scope = extract_scope(text)
    t = rest.strip().lower()

    if t in KICK_ALIASES:
        return ("kick", None, scope)

    mute_timed = parse_timed_prefix("мут", t)
    if mute_timed is not None:
        kind, value = mute_timed
        if kind == "days":
            return ("mute_days", value, scope)
        return ("mute_until", value, scope)

    if t in UNMUTE_ALIASES:
        return ("unmute", None, scope)

    ban_timed = parse_timed_prefix("бан", t)
    if ban_timed is not None:
        kind, value = ban_timed
        if kind == "days":
            return ("ban_days", value, scope)
        return ("ban_until", value, scope)

    ban_en_timed = parse_timed_prefix("ban", t)
    if ban_en_timed is not None:
        kind, value = ban_en_timed
        if kind == "days":
            return ("ban_days", value, scope)
        return ("ban_until", value, scope)

    if t in BAN_ALIASES:
        return ("ban", None, scope)
    if t in UNBAN_ALIASES:
        return ("unban", None, scope)
    return None


def parse_chat_settings_action(text: str) -> Optional[Tuple[str, Optional[str]]]:
    """
    Chat settings / filter control phrases (not necessarily a reply).
    Returns (action, value).
    """
    t = text.strip().lower()

    if t in {"настройки чата", "настройки", "chat settings"}:
        return ("show", None)

    if t in {"капча вкл", "капча включить", "captcha on"}:
        return ("captcha", "on")
    if t in {"капча выкл", "капча выключить", "captcha off"}:
        return ("captcha", "off")

    if t in {"фильтр ссылок вкл", "ссылки вкл"}:
        return ("filter_links", "on")
    if t in {"фильтр ссылок выкл", "ссылки выкл"}:
        return ("filter_links", "off")

    if t in {"фильтр слов вкл", "стопслова вкл"}:
        return ("filter_stopwords", "on")
    if t in {"фильтр слов выкл", "стопслова выкл"}:
        return ("filter_stopwords", "off")

    m_warn = re.match(r"^(?:лимит варнов|варн лимит|warn limit)\s+(\d+)$", t)
    if m_warn:
        return ("warn_limit", m_warn.group(1))

    m_add = re.match(r"^(?:стопслово|стоп слово)\s+добавить\s+(.+)$", t)
    if m_add:
        return ("stopword_add", m_add.group(1).strip())

    m_del = re.match(r"^(?:стопслово|стоп слово)\s+(?:удалить|убрать)\s+(.+)$", t)
    if m_del:
        return ("stopword_del", m_del.group(1).strip())

    return None


def is_moderation_reply_text(text: str) -> bool:
    """True if text looks like a moderation command (including bare «мут/бан …»)."""
    if parse_moderation_reply_action(text) is not None:
        return True
    if parse_warn_action(text) is not None:
        return True
    if parse_report_action(text) is not None:
        return True
    if parse_report_mod_action(text) is not None:
        return True
    if parse_ecosystem_admin_action(text) is not None:
        return True
    lowered = text.strip().lower()
    return lowered.startswith("мут") or lowered.startswith("бан") or lowered.startswith(
        "ban "
    )


TEXT_TO_ACTION = {
    "старт": "welcome",
    "start": "welcome",
    "помощь": "help",
    "команды": "help",
    "меню": "help",
    "help": "help",
    "моя статистика": "stats",
    "моя стата": "stats",
    "профиль": "stats",
    "статистика": "stats",
    "стата": "stats",
    "stats": "stats",
    "админ": "admin_help",
    "панель": "admin_help",
    "стат бот": "bot_stats",
    "статистика бота": "bot_stats",
    "botstats": "bot_stats",
    "репорты": "reports_list",
    "жалобы": "reports_list",
    "reports": "reports_list",
    "статус серверов": "mc_status",
    "сервера": "mc_status",
    "minecraft": "mc_status",
    "mc status": "mc_status",
}


def resolve_text_command(text: str) -> Optional[str]:
    """Map normalized text to an internal action name."""
    return TEXT_TO_ACTION.get(text)
