"""Один httpx.AsyncClient на приложение.

Создаётся при старте, закрывается при остановке: соединения переиспользуются,
а обработчики не создают клиентов на каждый запрос.
"""

from __future__ import annotations

import httpx

from app.config import Settings


def build_http_client(settings: Settings) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=settings.calendar_base_url,
        timeout=httpx.Timeout(
            connect=settings.calendar_connect_timeout,
            read=settings.calendar_read_timeout,
            write=settings.calendar_read_timeout,
            pool=settings.calendar_connect_timeout,
        ),
        limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
    )
