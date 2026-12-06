# Telegram Moderation Bot (ecosystem)

Self-hosted Telegram bot for group moderation, join captcha, and ecosystem administration.

> **Полное руководство пользователя (на русском):** [docs/USER_GUIDE.md](docs/USER_GUIDE.md)

## What it does

- Text-phrase interface (not slash-command based)
- Captcha for new group members (per-chat override)
- Reply moderation: mute / unmute / ban / unban / kick / warn
- Scoped punishments: `chat` (default), `экосистема`, `глобально`
- Per-chat moderators + ecosystem admins
- Chat settings: captcha, warn limit, link/stopword filters
- User reports (`репорт` / `жалоба`)
- Persistent `audit_log` + channel mirror
- Optional internal HTTP API for integrations
- SQL migrations under `app/db/migrations/`

## Tech stack

- Python 3.11+
- `python-telegram-bot` 20.7
- PostgreSQL + `asyncpg`
- `aiohttp` (optional API)
- `pydantic-settings`

## High-priority ecosystem features

- Elevated ban/mute sync across all known chats (FloodWait-aware)
- Report queue: `репорты`, `репорт закрыть N`, `репорт отклонить N`
- Single source of truth: `punishments` (legacy flags migrated in `004`)
- Unit tests: `pytest`
- Docker: `docker compose up --build`

## Setup

```bash
./setup.sh
./setup-db.sh
cp .env.example .env
./start.sh
```

Or with Docker:

```bash
cp .env.example .env
# set BOT_TOKEN, ADMIN_ID, LOGS_CHANNEL_ID, DB_PASSWORD
docker compose up --build -d
```

Migrations apply on startup.

## Tests

```bash
pip install -r requirements.txt
pytest
```

## Key phrases

**Users:** `старт`, `помощь`, `моя статистика`, reply `репорт` / `жалоба спам`

**Mods (reply):** `мут сутки`, `бан`, `кик`, `варн`, `снять варны`

**Staff scope:** `бан экосистема`, `мут глобально сутки`, `разбан экосистема`

**Owner:** `админ экосистемы` / `снять админа` (reply)

**Chat settings:** `настройки чата`, `капча вкл`, `лимит варнов 3`, `фильтр ссылок вкл`, `стопслово добавить xxx`

## Internal API

Set in `.env`:

```
API_ENABLED=true
API_HOST=127.0.0.1
API_PORT=8088
API_TOKEN=long_random_secret
```

Endpoints:

| Method | Path | Auth |
|--------|------|------|
| GET | `/health` | no |
| GET | `/v1/users/{id}/status?chat_id=` | Bearer |
| GET | `/v1/chats/{id}/settings` | Bearer |
| POST | `/v1/punishments` | Bearer |
| GET | `/v1/reports?chat_id=` | Bearer |

Header: `Authorization: Bearer <API_TOKEN>`

## Minecraft monitor

Проверка пула Java-серверов через **Server List Ping** (TCP handshake + status), не ICMP.

```env
MC_MONITOR_ENABLED=true
MC_MONITOR_CHAT_ID=-1001234567890
MC_MONITOR_SERVERS=Lobby|play.example.com:25565,Survival|mc.example.com
MC_MONITOR_INTERVAL_SECONDS=10
```

Уведомления в группу при переходе online↔offline. Ручная проверка: `статус серверов`.

Подробнее: [docs/USER_GUIDE.md](docs/USER_GUIDE.md) (раздел Minecraft).
