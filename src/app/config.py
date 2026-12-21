"""Настройки приложения. Читаются из окружения и .env через pydantic-settings."""

from __future__ import annotations

from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Все значения имеют безопасные для локального запуска значения по умолчанию."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Инфраструктура -------------------------------------------------
    database_url: str = "postgresql+asyncpg://booking:booking@localhost:5432/booking"
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)
    db_echo: bool = False

    # --- Авторизация ----------------------------------------------------
    jwt_secret: str = "local-development-secret-change-me"
    jwt_algorithm: str = "HS256"
    jwt_ttl_minutes: int = Field(default=120, ge=1)

    # --- Производственный календарь -------------------------------------
    calendar_base_url: str = "http://localhost:9000"
    calendar_connect_timeout: float = Field(default=1.0, gt=0)
    calendar_read_timeout: float = Field(default=2.0, gt=0)
    calendar_max_attempts: int = Field(default=3, ge=1)
    calendar_backoff_base: float = Field(default=0.2, ge=0)
    calendar_backoff_jitter: float = Field(default=0.15, ge=0)

    # --- Домен ----------------------------------------------------------
    app_timezone: str = "Europe/Moscow"
    booking_min_duration_minutes: int = Field(default=15, ge=1)
    booking_max_duration_hours: int = Field(default=8, ge=1)
    booking_active_limit: int = Field(default=5, ge=1)
    booking_slot_step_minutes: int = Field(default=15, ge=1)
    pending_booking_ttl_minutes: int = Field(default=15, ge=1)
    expiry_sweep_interval_seconds: float = Field(default=30.0, gt=0)

    # --- Расширение «Повторяющиеся брони» -------------------------------
    recurring_max_occurrences: int = Field(default=52, ge=1)
    recurring_horizon_days: int = Field(default=366, ge=1)

    # --- Пагинация ------------------------------------------------------
    default_page_size: int = Field(default=20, ge=1)
    max_page_size: int = Field(default=100, ge=1)

    @field_validator("calendar_base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @property
    def timezone(self) -> ZoneInfo:
        """Часовой пояс, в котором трактуются «рабочий день» и кратность 15 минутам."""
        return ZoneInfo(self.app_timezone)


@lru_cache
def get_settings() -> Settings:
    """Настройки как синглтон: конфиг читается один раз на процесс."""
    return Settings()
