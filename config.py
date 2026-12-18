"""Bot configuration using pydantic-settings for validation."""
from typing import Optional

import pytz
from pydantic import SecretStr, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Bot configuration settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Contest integration: separate switches for the worker and outbound posts.
    CONTESTS_ENABLED: bool = False
    CONTESTS_AUTO_DRAW: bool = False
    CONTESTS_PUBLICATION_ENABLED: bool = False
    CONTESTS_ACCOUNT_URL: str = ""
    CONTESTS_ENDPOINT: str = ""
    CONTESTS_TOKEN: SecretStr = SecretStr("")
    CONTESTS_ORGANIZERS: str = ""
    CONTESTS_ALLOWED_CHANNEL_IDS: str = ""
    CONTESTS_CHANNEL_ORGANIZERS: str = ""
    CONTESTS_SITE_FACTS: str = "age"
    CONTESTS_STATE_PATH: str = "contest-state/private.sqlite"

    # Telegram
    BOT_TOKEN: str = Field(..., description="Telegram bot token")
    ADMIN_ID: int = Field(..., description="Ecosystem owner user ID")
    ECOSYSTEM_NAME: str = Field(
        default="tgbot",
        description="Short name of the moderation ecosystem",
    )
    LOGS_CHANNEL_ID: int = Field(
        ...,
        description="Chat ID of the group/channel for moderation logs",
    )
    LOGS_TOPIC_ID: Optional[int] = Field(
        default=None,
        description=(
            "message_thread_id of a forum topic for moderation logs. "
            "Leave empty to post in the general/root topic"
        ),
    )

    # Minecraft server pool monitor (Java Status Protocol)
    MC_MONITOR_ENABLED: bool = Field(default=False)
    MC_MONITOR_CHAT_ID: Optional[int] = Field(
        default=None,
        description="Group/channel chat_id for up/down notifications",
    )
    MC_MONITOR_TOPIC_ID: Optional[int] = Field(
        default=None,
        description="Optional forum topic for Minecraft status messages",
    )
    MC_MONITOR_SERVERS: str = Field(
        default="",
        description=(
            "Comma-separated servers: host, host:port, or Label|host:port"
        ),
    )
    MC_MONITOR_INTERVAL_SECONDS: int = Field(default=10)
    MC_MONITOR_TIMEOUT_SECONDS: float = Field(default=3.0)
    MC_MONITOR_FAIL_THRESHOLD: int = Field(
        default=2,
        description="Consecutive failed probes before marking server offline",
    )
    MC_MONITOR_NOTIFY_ON_START: bool = Field(
        default=True,
        description="Send current status once when the bot starts",
    )

    # Database
    DB_HOST: str = Field(default="localhost")
    DB_PORT: int = Field(default=5432)
    DB_USER: str = Field(default="tgbot")
    DB_PASSWORD: str = Field(default="")
    DB_NAME: str = Field(default="tgbot")

    # Captcha for new group members
    CAPTCHA_ENABLED: bool = Field(default=True)
    CAPTCHA_TIMEOUT_SECONDS: int = Field(default=60)

    # Bot settings
    TIMEZONE: str = Field(default="Europe/Moscow")
    ANTI_SPAM_TIMER: int = Field(default=20)
    RATE_LIMIT_STATS: int = Field(default=5)

    # Internal HTTP API for ecosystem integrations
    API_ENABLED: bool = Field(default=False)
    API_HOST: str = Field(default="127.0.0.1")
    API_PORT: int = Field(default=8088)
    API_TOKEN: str = Field(
        default="",
        description="Bearer token for /v1 API. Empty rejects all authenticated routes.",
    )

    # Logging
    ERROR_LOGGING: bool = Field(default=True)
    LOG_LEVEL: str = Field(default="INFO", description="Console log level")
    LOG_FILE_LEVEL: str = Field(
        default="INFO",
        description="Log level for app modules in bot.log",
    )
    LOG_HTTP: bool = Field(
        default=False, description="Log every Telegram HTTP request (very noisy)"
    )
    LOG_INCOMING_UPDATES: bool = Field(
        default=False,
        description="Log each Telegram update in bot.log (noisy)",
    )
    LOG_FILE: str = Field(default="logs/bot.log")
    LOG_ERROR_FILE: str = Field(default="logs/errors.log")
    LOG_MAX_BYTES: int = Field(
        default=5_242_880, description="Max size per log file (5 MB)"
    )
    LOG_BACKUP_COUNT: int = Field(
        default=5, description="Number of rotated backups to keep"
    )
    LOG_TO_CONSOLE: bool = Field(default=True)

    @field_validator("LOGS_TOPIC_ID", "MC_MONITOR_TOPIC_ID", "MC_MONITOR_CHAT_ID", mode="before")
    @classmethod
    def empty_int_is_none(cls, v):
        if v is None or v == "" or v == 0:
            return None
        return int(v)

    @field_validator("TIMEZONE")
    @classmethod
    def validate_timezone(cls, v: str) -> str:
        try:
            pytz.timezone(v)
        except pytz.UnknownTimeZoneError as exc:
            raise ValueError(f"Invalid timezone: {v}") from exc
        return v

    @property
    def db_url(self) -> str:
        return (
            f"postgresql://{self.DB_USER}:{self.DB_PASSWORD}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        )


settings = Settings()
