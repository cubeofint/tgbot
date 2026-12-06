"""Minecraft server pool monitor via Java status protocol (not ICMP)."""
from __future__ import annotations

import asyncio
import html
import logging
from dataclasses import dataclass, field
from typing import Optional

from telegram import Bot
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import Application

from config import settings

logger = logging.getLogger(__name__)


@dataclass
class MinecraftServerTarget:
    """One monitored Minecraft Java endpoint."""

    key: str
    host: str
    port: int
    label: str

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}"


@dataclass
class ProbeResult:
    online: bool
    latency_ms: Optional[float] = None
    version: Optional[str] = None
    players_online: Optional[int] = None
    players_max: Optional[int] = None
    motd: Optional[str] = None
    error: Optional[str] = None


@dataclass
class ServerRuntimeState:
    online: Optional[bool] = None  # None = never probed
    fail_streak: int = 0
    last_result: Optional[ProbeResult] = None
    last_notified_online: Optional[bool] = None


def parse_minecraft_servers(raw: str) -> list[MinecraftServerTarget]:
    """
    Parse MC_MONITOR_SERVERS.
    Formats (comma-separated):
      play.example.com
      play.example.com:25565
      Lobby|play.example.com:25565
    """
    servers: list[MinecraftServerTarget] = []
    for chunk in raw.split(","):
        item = chunk.strip()
        if not item:
            continue
        label = item
        address = item
        if "|" in item:
            label, address = item.split("|", 1)
            label = label.strip() or address.strip()
            address = address.strip()

        host = address
        port = 25565
        if address.count(":") == 1 and not address.startswith("["):
            host_part, port_part = address.rsplit(":", 1)
            if port_part.isdigit():
                host = host_part
                port = int(port_part)
        elif address.startswith("[") and "]:" in address:
            # IPv6 literal [addr]:port
            host, port_part = address.rsplit("]:", 1)
            host = host[1:]
            port = int(port_part)

        key = f"{host}:{port}".lower()
        servers.append(
            MinecraftServerTarget(key=key, host=host, port=port, label=label)
        )
    return servers


async def probe_java_server(
    host: str,
    port: int,
    *,
    timeout: float,
) -> ProbeResult:
    """
    Full Minecraft Java Server List Ping:
    TCP connect → handshake → status request → JSON response (+ latency).
    """
    try:
        from mcstatus import JavaServer
    except ImportError:
        return ProbeResult(
            online=False,
            error="mcstatus не установлен (pip install mcstatus)",
        )

    try:
        server = JavaServer(host, port, timeout=timeout)
        status = await server.async_status(tries=1)
        motd = None
        try:
            motd = status.motd.to_plain()
        except Exception:
            motd = str(getattr(status, "description", "") or "") or None
        if motd:
            motd = " ".join(motd.split())
            if len(motd) > 120:
                motd = motd[:117] + "..."

        version = None
        if status.version:
            version = getattr(status.version, "name", None) or str(status.version)

        players_online = None
        players_max = None
        if status.players:
            players_online = status.players.online
            players_max = status.players.max

        return ProbeResult(
            online=True,
            latency_ms=float(status.latency) if status.latency is not None else None,
            version=version,
            players_online=players_online,
            players_max=players_max,
            motd=motd,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        err = str(exc).strip() or exc.__class__.__name__
        if len(err) > 200:
            err = err[:197] + "..."
        return ProbeResult(online=False, error=err)


def _format_online_message(target: MinecraftServerTarget, result: ProbeResult) -> str:
    parts = [
        f"✅ <b>Сервер доступен</b>",
        f"<b>{html.escape(target.label)}</b>",
        f"<code>{html.escape(target.address)}</code>",
    ]
    details = []
    if result.latency_ms is not None:
        details.append(f"пинг протокола: <b>{result.latency_ms:.0f}</b> мс")
    if result.version:
        details.append(f"версия: <b>{html.escape(result.version)}</b>")
    if result.players_online is not None and result.players_max is not None:
        details.append(
            f"игроки: <b>{result.players_online}</b>/<b>{result.players_max}</b>"
        )
    if result.motd:
        details.append(f"MOTD: <i>{html.escape(result.motd)}</i>")
    if details:
        parts.append("")
        parts.extend(f"• {line}" for line in details)
    parts.append("")
    parts.append("<i>Проверка: Minecraft Java Status Protocol (handshake)</i>")
    return "\n".join(parts)


def _format_offline_message(target: MinecraftServerTarget, result: ProbeResult) -> str:
    parts = [
        f"⛔ <b>Сервер недоступен</b>",
        f"<b>{html.escape(target.label)}</b>",
        f"<code>{html.escape(target.address)}</code>",
    ]
    if result.error:
        parts.append("")
        parts.append(f"Причина: <code>{html.escape(result.error)}</code>")
    parts.append("")
    parts.append(
        "<i>Не удалось выполнить status-handshake Minecraft "
        "(TCP + протокол списка серверов).</i>"
    )
    return "\n".join(parts)


def _format_snapshot_line(target: MinecraftServerTarget, result: ProbeResult) -> str:
    if result.online:
        extra = []
        if result.latency_ms is not None:
            extra.append(f"{result.latency_ms:.0f} мс")
        if result.players_online is not None and result.players_max is not None:
            extra.append(f"{result.players_online}/{result.players_max}")
        suffix = f" ({', '.join(extra)})" if extra else ""
        return (
            f"✅ <b>{html.escape(target.label)}</b> "
            f"<code>{html.escape(target.address)}</code>{suffix}"
        )
    err = f" — {html.escape(result.error)}" if result.error else ""
    return (
        f"⛔ <b>{html.escape(target.label)}</b> "
        f"<code>{html.escape(target.address)}</code>{err}"
    )


async def _send_monitor_message(bot: Bot, text: str) -> None:
    kwargs: dict = {
        "chat_id": settings.MC_MONITOR_CHAT_ID,
        "text": text,
        "parse_mode": ParseMode.HTML,
        "disable_web_page_preview": True,
    }
    if settings.MC_MONITOR_TOPIC_ID is not None:
        kwargs["message_thread_id"] = settings.MC_MONITOR_TOPIC_ID
    try:
        await bot.send_message(**kwargs)
    except TelegramError as exc:
        logger.error("Minecraft monitor notify failed: %s", exc)


@dataclass
class MinecraftMonitor:
    servers: list[MinecraftServerTarget] = field(default_factory=list)
    states: dict[str, ServerRuntimeState] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for server in self.servers:
            self.states.setdefault(server.key, ServerRuntimeState())

    async def probe_all(self) -> list[tuple[MinecraftServerTarget, ProbeResult]]:
        timeout = float(settings.MC_MONITOR_TIMEOUT_SECONDS)
        results: list[tuple[MinecraftServerTarget, ProbeResult]] = []
        # Parallel probes with bounded concurrency
        sem = asyncio.Semaphore(8)

        async def _one(target: MinecraftServerTarget):
            async with sem:
                result = await probe_java_server(
                    target.host, target.port, timeout=timeout
                )
                return target, result

        pairs = await asyncio.gather(*[_one(s) for s in self.servers])
        results.extend(pairs)
        return results

    async def tick(self, bot: Bot, *, notify: bool = True) -> None:
        if not self.servers:
            return

        threshold = max(1, int(settings.MC_MONITOR_FAIL_THRESHOLD))
        pairs = await self.probe_all()

        for target, result in pairs:
            state = self.states.setdefault(target.key, ServerRuntimeState())
            state.last_result = result

            if result.online:
                state.fail_streak = 0
                effective_online = True
            else:
                state.fail_streak += 1
                # Stay "online" until consecutive failures reach threshold,
                # unless we never confirmed online yet.
                if state.online is True and state.fail_streak < threshold:
                    effective_online = True
                else:
                    effective_online = False

            previous = state.online
            state.online = effective_online

            if not notify:
                continue

            # First successful observation: optional bootstrap notify
            if previous is None:
                if settings.MC_MONITOR_NOTIFY_ON_START:
                    text = (
                        _format_online_message(target, result)
                        if effective_online
                        else _format_offline_message(target, result)
                    )
                    await _send_monitor_message(bot, text)
                    state.last_notified_online = effective_online
                continue

            if effective_online == previous:
                continue
            if state.last_notified_online == effective_online:
                continue

            text = (
                _format_online_message(target, result)
                if effective_online
                else _format_offline_message(target, result)
            )
            await _send_monitor_message(bot, text)
            state.last_notified_online = effective_online
            logger.info(
                "Minecraft %s -> %s (%s)",
                target.address,
                "online" if effective_online else "offline",
                result.error or "ok",
            )

    async def snapshot_text(self) -> str:
        pairs = await self.probe_all()
        lines = ["<b>Статус Minecraft-серверов</b>", ""]
        for target, result in pairs:
            lines.append(_format_snapshot_line(target, result))
            self.states.setdefault(target.key, ServerRuntimeState()).last_result = result
        lines.append("")
        lines.append(
            "<i>Проверка: Java Status Protocol (TCP handshake), "
            f"интервал {settings.MC_MONITOR_INTERVAL_SECONDS} с.</i>"
        )
        return "\n".join(lines)


_monitor: Optional[MinecraftMonitor] = None


def get_monitor() -> Optional[MinecraftMonitor]:
    return _monitor


def init_monitor_from_settings() -> Optional[MinecraftMonitor]:
    global _monitor
    if not settings.MC_MONITOR_ENABLED:
        _monitor = None
        return None
    servers = parse_minecraft_servers(settings.MC_MONITOR_SERVERS)
    if not servers:
        logger.warning("MC_MONITOR_ENABLED but MC_MONITOR_SERVERS is empty")
        _monitor = None
        return None
    if settings.MC_MONITOR_CHAT_ID is None:
        logger.warning("MC_MONITOR_ENABLED but MC_MONITOR_CHAT_ID is not set")
        _monitor = None
        return None
    _monitor = MinecraftMonitor(servers=servers)
    logger.info(
        "Minecraft monitor: %s server(s), every %ss → chat %s",
        len(servers),
        settings.MC_MONITOR_INTERVAL_SECONDS,
        settings.MC_MONITOR_CHAT_ID,
    )
    return _monitor


async def start_minecraft_monitor_loop(application: Application) -> None:
    monitor = init_monitor_from_settings()
    if monitor is None:
        return

    bot = application.bot
    interval = max(5, int(settings.MC_MONITOR_INTERVAL_SECONDS))
    # First tick immediately
    try:
        await monitor.tick(bot, notify=True)
    except Exception:
        logger.exception("Minecraft monitor initial tick failed")

    while True:
        await asyncio.sleep(interval)
        try:
            await monitor.tick(bot, notify=True)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Minecraft monitor tick failed")
