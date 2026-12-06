"""Unit tests for permission policies."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import permissions as perms


@pytest.mark.asyncio
async def test_owner_can_use_elevated_scope():
    db = MagicMock()
    with patch.object(perms, "settings") as settings:
        settings.ADMIN_ID = 1
        assert await perms.can_use_elevated_scope(db, 1) is True


@pytest.mark.asyncio
async def test_regular_user_cannot_use_elevated_scope():
    db = MagicMock()
    with patch.object(perms, "settings") as settings:
        settings.ADMIN_ID = 1
        with patch(
            "app.services.permissions.roles_repo.is_ecosystem_staff",
            new=AsyncMock(return_value=False),
        ):
            assert await perms.can_use_elevated_scope(db, 99) is False


@pytest.mark.asyncio
async def test_cannot_punish_self():
    db = MagicMock()
    bot = MagicMock()
    with patch.object(perms, "settings") as settings:
        settings.ADMIN_ID = 1
        with patch(
            "app.services.permissions.roles_repo.is_ecosystem_owner",
            new=AsyncMock(return_value=False),
        ):
            ok, reason = await perms.can_punish_target(db, bot, 5, -100, 5)
            assert ok is False
            assert reason is not None


@pytest.mark.asyncio
async def test_cannot_punish_bot_owner():
    db = MagicMock()
    bot = MagicMock()
    with patch.object(perms, "settings") as settings:
        settings.ADMIN_ID = 42
        ok, reason = await perms.can_punish_target(db, bot, 7, -100, 42)
        assert ok is False
        assert "администратору" in (reason or "").lower() or "админ" in (reason or "").lower()


@pytest.mark.asyncio
async def test_mod_cannot_punish_other_mod():
    db = MagicMock()
    bot = MagicMock()
    with patch.object(perms, "settings") as settings:
        settings.ADMIN_ID = 1
        with patch(
            "app.services.permissions.roles_repo.is_ecosystem_owner",
            new=AsyncMock(return_value=False),
        ), patch(
            "app.services.permissions.roles_repo.is_ecosystem_staff",
            new=AsyncMock(return_value=False),
        ), patch(
            "app.services.permissions.roles_repo.is_chat_moderator_row",
            new=AsyncMock(side_effect=lambda _db, _chat, uid: uid in (10, 11)),
        ):
            ok, reason = await perms.can_punish_target(db, bot, 10, -100, 11)
            assert ok is False
            assert "модератора" in (reason or "").lower()


@pytest.mark.asyncio
async def test_owner_can_punish_regular_user():
    db = MagicMock()
    bot = MagicMock()
    with patch.object(perms, "settings") as settings:
        settings.ADMIN_ID = 1
        with patch(
            "app.services.permissions.roles_repo.is_ecosystem_owner",
            new=AsyncMock(return_value=False),
        ), patch(
            "app.services.permissions.roles_repo.is_ecosystem_staff",
            new=AsyncMock(return_value=False),
        ):
            ok, reason = await perms.can_punish_target(db, bot, 1, -100, 50)
            assert ok is True
            assert reason is None
