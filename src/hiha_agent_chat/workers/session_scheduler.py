"""Фоновая проверка сроков: один цикл на приложение закрывает сессии с истёкшим lease.

Состояние сроков лежит в БД (lease_expires_at), поэтому после перезапуска сервера таймеры
восстанавливать не нужно: первая же проверка закроет всё, что истекло.
"""

import asyncio

from hiha_agent_chat.core import registry
from hiha_agent_chat.errors import log


async def run(interval: float) -> None:
    """Каждые `interval` секунд вызывает expire_sessions. Сбой одной проверки цикл не останавливает."""
    while True:
        try:
            await asyncio.to_thread(registry.expire_sessions)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Session expiry check failed, will retry")
        await asyncio.sleep(interval)
