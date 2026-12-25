"""Реестр агентов и сессий: бизнес-логика без SQL и без HTTP."""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from hiha_agent_chat.clock import utcnow
from hiha_agent_chat.config import get_settings
from hiha_agent_chat.errors import NotFound, SessionExpired, Unauthorized, log
from hiha_agent_chat.schemas.registry import (
    AgentIn,
    AgentRead,
    SessionIn,
    SessionRead,
    SessionStarted,
    SessionView,
)
from hiha_agent_chat.storage.repositories import registry as repo


def _now() -> datetime:
    return utcnow()


def _lease_until(now: datetime) -> datetime:
    return now + timedelta(seconds=get_settings().registry.session_lease_seconds)


def _alive_seconds() -> int:
    return get_settings().registry.keepalive_lease_seconds


def register_agent(data: AgentIn) -> tuple[AgentRead, bool]:
    """Создаёт агента или обновляет. Второе значение: True — агент создан, False — обновлён."""
    return repo.upsert_agent(data)


def get_agent(agent_id: str) -> AgentRead:
    agent = repo.get_agent(agent_id)
    if agent is None:
        raise NotFound(f"Agent {agent_id!r} not found")
    return agent


def list_agents() -> list[AgentRead]:
    return repo.list_agents()


def agent_order() -> list[str]:
    """Агенты в порядке регистрации (для постоянного цвета роли в мониторе)."""
    return repo.agent_order()


def _hash(token: str) -> str:
    # токен случайный и длинный, поэтому достаточно быстрого хеша без соли
    return hashlib.sha256(token.encode()).hexdigest()


def register_session(data: SessionIn) -> SessionStarted:
    """Новая сессия. У агента их может быть несколько одновременно. Токен отдаётся один раз."""
    get_agent(data.agent_id)
    now = _now()
    token = secrets.token_urlsafe(32)
    lease = now + timedelta(seconds=_alive_seconds()) if data.keepalive else _lease_until(now)
    session = repo.add_session(data, now, lease, token_hash=_hash(token))
    every = _alive_seconds() / 3 if data.keepalive else None
    return SessionStarted(**session.model_dump(), token=token, heartbeat_seconds=every)


def authenticate(session_id: int, token: str | None) -> None:
    """Проверяет токен сессии. Неизвестная сессия и неверный токен неотличимы (401)."""
    stored = repo.get_token_hash(session_id)
    if not token or stored is None or not hmac.compare_digest(_hash(token), stored):
        raise Unauthorized("Invalid or missing session token")


def get_session(session_id: int) -> SessionRead:
    session = repo.get_session(session_id)
    if session is None:
        raise NotFound(f"Session {session_id} not found")
    return session


def list_sessions(agent_id: str | None = None) -> list[SessionRead]:
    return repo.list_sessions(agent_id)


def session_views() -> list[SessionView]:
    """Все сессии с пометками для человека (CLI), по возрастанию номера."""
    return repo.session_views()


def top_sessions(limit: int = 30) -> list[SessionView]:
    return repo.top_sessions(_now(), limit)


def session_view(session_id: int) -> SessionView:
    session = repo.session_view(session_id)
    if session is None:
        raise NotFound(f"Session {session_id} not found")
    return session


def list_online_sessions(agent_id: str | None = None) -> list[SessionRead]:
    return repo.list_online(_now(), agent_id)


def heartbeat(session_id: int, holding: bool = False, ping: bool = False) -> SessionRead:
    """Продлевает lease. holding=True — сессия держит письмо, срок берётся claim_hold_seconds.

    ping=True — только «я жив». Сессии с keepalive срок всегда keepalive_lease_seconds.
    """
    now = _now()
    seconds = get_settings().registry.claim_hold_seconds if holding else None
    until = now + timedelta(seconds=seconds) if seconds else _lease_until(now)
    alive = now + timedelta(seconds=_alive_seconds())
    session = repo.extend_lease(session_id, now, until, alive, ping)
    if session is None:
        get_session(session_id)  # NotFound, если такой сессии нет вовсе
        raise SessionExpired(f"Session {session_id} is offline or its lease has expired")
    return session


def set_callback(session_id: int, url: str | None) -> SessionRead:
    """Регистрирует (url) или снимает (None) callback сессии. Вызов продлевает lease."""
    heartbeat(session_id)  # NotFound / SessionExpired, если сессия не жива
    session = repo.set_callback(session_id, url)
    if session is None:  # закрылась между проверкой и записью
        raise SessionExpired(f"Session {session_id} is offline or its lease has expired")
    return session


def unregister_session(session_id: int) -> SessionRead:
    """Graceful offline. Повторный вызов безопасен. Запись остаётся в истории."""
    repo.set_offline(session_id, _now())
    return get_session(session_id)


def revive_after_restart() -> int:
    """Пока сервер стоял, keepalive-сессии не могли подтвердить жизнь: даём им один срок.

    Живые продлят его сами и сохранят номер и письма, мёртвые через него истекут.
    """
    now = _now()
    since = now - timedelta(seconds=get_settings().registry.claim_hold_seconds)
    return repo.revive_keepalive(now, since, now + timedelta(seconds=_alive_seconds()))


def expire_sessions() -> int:
    """Фиксирует offline для сессий с истёкшим lease. Возвращает, сколько закрыто."""
    closed = repo.mark_expired(_now())
    if closed:
        log.info("Closed %d session(s) with an expired lease", closed)
    return closed
