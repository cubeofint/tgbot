"""Unit tests for phrase parsing."""
from __future__ import annotations

from app.domain.types import PunishmentScope
from utils import (
    extract_scope,
    parse_chat_settings_action,
    parse_ecosystem_admin_action,
    parse_moderation_reply_action,
    parse_report_action,
    parse_report_mod_action,
    parse_warn_action,
)


def test_extract_scope_ecosystem():
    rest, scope = extract_scope("бан экосистема сутки")
    assert scope == PunishmentScope.ECOSYSTEM
    assert "экосистема" not in rest
    assert "бан" in rest
    assert "сутки" in rest


def test_extract_scope_global():
    rest, scope = extract_scope("мут глобально 10m")
    assert scope == PunishmentScope.GLOBAL
    assert rest.startswith("мут")


def test_ban_ecosystem_days():
    action, extra, scope = parse_moderation_reply_action("бан экосистема сутки")
    assert action == "ban_days"
    assert extra == 1
    assert scope == PunishmentScope.ECOSYSTEM


def test_mute_global_until():
    action, extra, scope = parse_moderation_reply_action("мут глобально 10m")
    assert action == "mute_until"
    assert isinstance(extra, int)
    assert scope == PunishmentScope.GLOBAL


def test_chat_scope_default():
    action, extra, scope = parse_moderation_reply_action("бан")
    assert action == "ban"
    assert extra is None
    assert scope == PunishmentScope.CHAT


def test_warn_with_reason():
    assert parse_warn_action("варн спам") == ("warn", "спам")
    assert parse_warn_action("снять варны") == ("clear", None)


def test_report_user_vs_mod():
    assert parse_report_action("репорт") == ("report", None)
    assert parse_report_action("жалоба флуд") == ("report", "флуд")
    assert parse_report_action("репорт закрыть 12") is None
    assert parse_report_mod_action("репорты") == ("list", None)
    assert parse_report_mod_action("репорт закрыть 12") == ("resolve", 12)
    assert parse_report_mod_action("репорт отклонить 3") == ("dismiss", 3)


def test_ecosystem_admin_phrases():
    assert parse_ecosystem_admin_action("админ экосистемы") == "grant"
    assert parse_ecosystem_admin_action("снять админа") == "revoke"


def test_chat_settings_phrases():
    assert parse_chat_settings_action("капча вкл") == ("captcha", "on")
    assert parse_chat_settings_action("лимит варнов 5") == ("warn_limit", "5")
    assert parse_chat_settings_action("стопслово добавить xxx")[0] == "stopword_add"
