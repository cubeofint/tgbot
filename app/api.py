"""Internal HTTP API for ecosystem integrations."""
from __future__ import annotations

import logging
from typing import Any, Optional

from app.db import db
from app.domain.types import PunishmentScope, PunishmentType
from app.repositories import chats as chats_repo
from app.repositories import punishments as punishments_repo
from app.repositories import reports as reports_repo
from config import settings

logger = logging.getLogger(__name__)


def _unauthorized(web):
    return web.json_response({"error": "unauthorized"}, status=401)


def _check_auth(request) -> bool:
    token = settings.API_TOKEN
    if not token:
        return False
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        return header[7:].strip() == token
    return request.headers.get("X-API-Token", "") == token


def build_app():
    from aiohttp import web

    async def health(_: Any):
        return web.json_response(
            {
                "status": "ok",
                "ecosystem": settings.ECOSYSTEM_NAME,
                "db": bool(db.pool),
            }
        )

    async def user_status(request):
        if not _check_auth(request):
            return _unauthorized(web)
        try:
            user_id = int(request.match_info["user_id"])
        except (KeyError, ValueError):
            return web.json_response({"error": "invalid user_id"}, status=400)

        chat_id_raw = request.rel_url.query.get("chat_id")
        chat_id = int(chat_id_raw) if chat_id_raw else None

        ban = await punishments_repo.get_active_punishment(
            db, user_id, punishment_type="ban", chat_id=chat_id
        )
        mute = await punishments_repo.get_active_punishment(
            db, user_id, punishment_type="mute", chat_id=chat_id
        )
        legacy_ban, ban_until = await db.get_ban_status(user_id)
        legacy_muted, mute_until = await db.is_muted(user_id)

        return web.json_response(
            {
                "user_id": user_id,
                "chat_id": chat_id,
                "ban": ban,
                "mute": mute,
                "legacy": {
                    "banned": legacy_ban,
                    "ban_until": ban_until,
                    "muted": legacy_muted,
                    "mute_until": mute_until,
                },
            }
        )

    async def chat_settings_get(request):
        if not _check_auth(request):
            return _unauthorized(web)
        try:
            chat_id = int(request.match_info["chat_id"])
        except (KeyError, ValueError):
            return web.json_response({"error": "invalid chat_id"}, status=400)
        data = await chats_repo.get_chat_settings(db, chat_id)
        return web.json_response(data)

    async def create_punishment(request):
        if not _check_auth(request):
            return _unauthorized(web)
        try:
            body: dict[str, Any] = await request.json()
        except Exception:
            return web.json_response({"error": "invalid json"}, status=400)

        try:
            user_id = int(body["user_id"])
            punishment_type = str(body["type"])
            scope = str(body.get("scope", PunishmentScope.GLOBAL.value))
            until_ts = int(body.get("until_ts") or 0)
            created_by = int(body.get("created_by") or settings.ADMIN_ID)
            chat_id = body.get("chat_id")
            chat_id_i = int(chat_id) if chat_id is not None else None
            reason = body.get("reason")
        except (KeyError, TypeError, ValueError) as exc:
            return web.json_response({"error": f"bad payload: {exc}"}, status=400)

        if punishment_type not in (
            PunishmentType.MUTE.value,
            PunishmentType.BAN.value,
        ):
            return web.json_response({"error": "type must be mute|ban"}, status=400)
        if scope not in {s.value for s in PunishmentScope}:
            return web.json_response({"error": "invalid scope"}, status=400)
        if scope == PunishmentScope.CHAT.value and chat_id_i is None:
            return web.json_response(
                {"error": "chat_id required for chat scope"}, status=400
            )

        await db.add_user(user_id)
        ok = await punishments_repo.apply_punishment(
            db,
            user_id=user_id,
            chat_id=chat_id_i if scope == PunishmentScope.CHAT.value else None,
            punishment_type=punishment_type,
            scope=scope,
            until_ts=until_ts,
            created_by=created_by,
            reason=reason,
        )
        if not ok:
            return web.json_response({"error": "db_failed"}, status=500)
        return web.json_response({"ok": True})

    async def open_reports(request):
        if not _check_auth(request):
            return _unauthorized(web)
        chat_id_raw = request.rel_url.query.get("chat_id")
        if chat_id_raw:
            try:
                chat_id = int(chat_id_raw)
            except ValueError:
                return web.json_response({"error": "invalid chat_id"}, status=400)
            rows = await reports_repo.list_open_reports(db, chat_id)
            return web.json_response({"reports": rows})
        count = await reports_repo.count_open_reports(db)
        return web.json_response({"open_count": count})

    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_get("/v1/users/{user_id}/status", user_status)
    app.router.add_get("/v1/chats/{chat_id}/settings", chat_settings_get)
    app.router.add_post("/v1/punishments", create_punishment)
    app.router.add_get("/v1/reports", open_reports)
    return app


async def start_api_server() -> Optional[Any]:
    if not settings.API_ENABLED:
        logger.info("Internal API disabled (API_ENABLED=false)")
        return None

    try:
        from aiohttp import web
    except ImportError:
        logger.error(
            "API_ENABLED=true, but aiohttp is not installed. "
            "Run: pip install 'aiohttp>=3.9.0'"
        )
        return None

    app = build_app()
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, settings.API_HOST, settings.API_PORT)
    await site.start()
    logger.info(
        "Internal API listening on http://%s:%s",
        settings.API_HOST,
        settings.API_PORT,
    )
    return runner


async def stop_api_server(runner: Optional[Any]) -> None:
    if runner is None:
        return
    await runner.cleanup()
    logger.info("Internal API stopped")
