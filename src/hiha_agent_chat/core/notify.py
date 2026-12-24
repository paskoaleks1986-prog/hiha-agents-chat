"""Колбэки: стучим по адресу сессии, когда ей пришло письмо.

Это ускоритель, а не гарантия: письмо в любом случае ждёт в очереди, а сессия забирает его
через inbox (или узнаёт через long-poll /wait). При сбое повторяем с нарастающей паузой
(callback_retries раз), затем снимаем callback: дальше только опрос.

- Стучим только живым и свободным сессиям с callback. Занятой (держит письмо) и сессии без
  callback не звоним: процесс, которому слать, нам неизвестен.
- Перед уведомлением пауза callback_delay_seconds; письма, пришедшие за неё, склеиваются в одно.
"""

import json
import threading
import urllib.request
from datetime import timedelta
from typing import Any

from hiha_agent_chat.clock import utcnow
from hiha_agent_chat.config import get_settings
from hiha_agent_chat.errors import log
from hiha_agent_chat.storage.repositories import chat
from hiha_agent_chat.storage.repositories import registry as repo

_timers: dict[int, threading.Timer] = {}  # session_id -> ожидающее уведомление
_lock = threading.Lock()


def _delay() -> float:
    return get_settings().registry.callback_delay_seconds


def notify_new_mail(roles: list[str], session_ids: list[int]) -> None:
    """Планирует уведомления сессиям, которым может достаться новое письмо."""
    targets = set(session_ids)
    for role in roles:
        targets |= {s.id for s in repo.list_online(utcnow(), role)}
    for sid in targets:
        session = repo.get_session(sid)
        if session is not None and session.callback_url:
            _schedule(sid)


def _retry_delay(attempt: int) -> float:
    """Пауза перед повтором номер `attempt` (с единицы): база, затем вдвое больше каждый раз."""
    return get_settings().registry.callback_retry_seconds * 2 ** (attempt - 1)


def _schedule(session_id: int, delay: float | None = None, attempt: int = 0) -> None:
    with _lock:
        if session_id in _timers:  # уведомление уже ждёт своей паузы: письма склеиваются
            return
        timer = threading.Timer(_delay() if delay is None else delay, _fire, (session_id, attempt))
        timer.daemon = True
        _timers[session_id] = timer
        timer.start()


def _fire(session_id: int, attempt: int = 0) -> None:
    with _lock:
        _timers.pop(session_id, None)
    try:
        session = repo.get_session(session_id)
        if session is None or session.status != "online" or not session.callback_url:
            return
        hold = timedelta(seconds=get_settings().registry.claim_hold_seconds)
        limit = get_settings().registry.topic_message_limit
        per_role = get_settings().registry.topic_sessions_per_role
        if chat.holds_claim(session_id, hold, limit, per_role):  # занята: узнает, когда ответит
            return
        counts = chat.pending(session_id, hold, limit, per_role)
        if counts:
            _post(
                session.callback_url,
                {
                    "event": "new_mail",
                    "session_id": session_id,
                    "pending": [{"topic_id": t, "count": n} for t, n in sorted(counts.items())],
                },
            )
    except Exception as exc:  # сбой колбэка не должен влиять на отправку письма
        _failed(session_id, attempt, exc)


def _failed(session_id: int, attempt: int, exc: Exception) -> None:
    """Повторяем с нарастающей паузой; когда повторы кончились, снимаем callback (остаётся опрос)."""
    if attempt < get_settings().registry.callback_retries:
        log.warning("Callback for session %s failed (%s), retry %d", session_id, exc, attempt + 1)
        _schedule(session_id, _retry_delay(attempt + 1), attempt + 1)
        return
    log.warning(
        "Callback for session %s removed after %d failed attempts: %s", session_id, attempt + 1, exc
    )
    try:
        repo.set_callback(session_id, None)
    except Exception:
        log.exception("Cannot remove the broken callback of session %s", session_id)


def _post(url: str, payload: dict[str, Any]) -> None:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    urllib.request.urlopen(request, timeout=3).close()  # noqa: S310 - адрес проверен: только localhost
