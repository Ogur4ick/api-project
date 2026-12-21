"""Клиент производственного календаря (контракт isdayoff.ru).

Ответ: "0" — рабочий день, "1" — выходной, "100" — некорректная дата.

Поведение при сбоях:
* таймаут, обрыв соединения и 5xx повторяются с экспоненциальной паузой и
  джиттером; 4xx не повторяются;
* успешный ответ кэшируется по дате на время жизни процесса;
* если все попытки исчерпаны, применяется запасное правило «пн–пт рабочие»,
  а вызывающая сторона получает признак stale=True.
"""

from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass
from datetime import date

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)

WORKING = "0"
DAY_OFF = "1"


@dataclass(frozen=True)
class WorkdayInfo:
    """Результат проверки дня: значение и признак приблизительности."""

    is_working: bool
    stale: bool


class ProductionCalendar:
    def __init__(self, client: httpx.AsyncClient, settings: Settings) -> None:
        self._client = client
        self._settings = settings
        self._cache: dict[date, bool] = {}
        self._timeout = httpx.Timeout(
            connect=settings.calendar_connect_timeout,
            read=settings.calendar_read_timeout,
            write=settings.calendar_read_timeout,
            pool=settings.calendar_connect_timeout,
        )

    @property
    def cache_size(self) -> int:
        return len(self._cache)

    def clear_cache(self) -> None:
        self._cache.clear()

    async def is_working_day(self, day: date) -> WorkdayInfo:
        cached = self._cache.get(day)
        if cached is not None:
            return WorkdayInfo(is_working=cached, stale=False)

        verdict = await self._fetch(day)
        if verdict is not None:
            self._cache[day] = verdict
            return WorkdayInfo(is_working=verdict, stale=False)

        logger.warning("Календарь недоступен для %s, применяю запасное правило", day)
        return WorkdayInfo(is_working=self._weekday_rule(day), stale=True)

    async def _fetch(self, day: date) -> bool | None:
        """Возвращает результат опроса или None, если календарь бесполезен."""
        attempts = self._settings.calendar_max_attempts
        path = f"/{day:%Y%m%d}"
        for attempt in range(1, attempts + 1):
            try:
                response = await self._client.get(path, timeout=self._timeout)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                logger.warning(
                    "Календарь: попытка %s/%s для %s не удалась (%s)",
                    attempt,
                    attempts,
                    day,
                    type(exc).__name__,
                )
            else:
                if response.status_code == 200:
                    parsed = self._parse(response.text)
                    if parsed is not None:
                        return parsed
                    logger.warning("Календарь: неожиданный ответ %r", response.text[:16])
                elif 400 <= response.status_code < 500:
                    # Повторять 4xx бессмысленно: это наша ошибка в запросе.
                    logger.warning(
                        "Календарь: ответ %s для %s, повтор не выполняется",
                        response.status_code,
                        day,
                    )
                    return None
                else:
                    logger.warning(
                        "Календарь: ответ %s для %s (попытка %s/%s)",
                        response.status_code,
                        day,
                        attempt,
                        attempts,
                    )
            if attempt < attempts:
                await asyncio.sleep(self._backoff(attempt))
        return None

    def _backoff(self, attempt: int) -> float:
        base = self._settings.calendar_backoff_base * (2 ** (attempt - 1))
        # Джиттер размазывает одновременные повторы; криптостойкость не нужна.
        return base + random.uniform(0, self._settings.calendar_backoff_jitter)  # noqa: S311

    @staticmethod
    def _parse(raw: str) -> bool | None:
        token = raw.strip()
        if token == WORKING:
            return True
        if token == DAY_OFF:
            return False
        return None

    @staticmethod
    def _weekday_rule(day: date) -> bool:
        return day.weekday() < 5
