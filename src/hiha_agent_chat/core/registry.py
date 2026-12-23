"""Реестр агентов и сессий: бизнес-логика без SQL и без HTTP."""

from datetime import datetime, timedelta

from hiha_agent_chat.clock import utcnow
from hiha_agent_chat.config import get_settings
from hiha_agent_chat.schemas.registry import AgentIn, AgentRead, SessionIn, SessionRead
from hiha_agent_chat.storage.repositories import registry as repo


class RegistryError(Exception):
    pass


class NotFound(RegistryError):
    pass


class SessionExpired(RegistryError):
    """Сессия уже offline или её lease истёк: клиенту нужно зарегистрировать новую."""


def _now() -> datetime:
    return utcnow()


def _lease_until(now: datetime) -> datetime:
    return now + timedelta(seconds=get_settings().registry.session_lease_seconds)


def register_agent(data: AgentIn) -> AgentRead:
    return repo.upsert_agent(data)


def get_agent(agent_id: str) -> AgentRead:
    agent = repo.get_agent(agent_id)
    if agent is None:
        raise NotFound(f"agent {agent_id!r} not found")
    return agent


def list_agents() -> list[AgentRead]:
    return repo.list_agents()


def register_session(data: SessionIn) -> SessionRead:
    """Новая сессия. У агента их может быть несколько одновременно."""
    get_agent(data.agent_id)
    now = _now()
    return repo.add_session(data, now, _lease_until(now))


def get_session(session_id: int) -> SessionRead:
    session = repo.get_session(session_id)
    if session is None:
        raise NotFound(f"session {session_id} not found")
    return session


def list_sessions(agent_id: str | None = None) -> list[SessionRead]:
    return repo.list_sessions(agent_id)


def list_online_sessions(agent_id: str | None = None) -> list[SessionRead]:
    return repo.list_online(_now(), agent_id)


def heartbeat(session_id: int) -> SessionRead:
    now = _now()
    session = repo.extend_lease(session_id, now, _lease_until(now))
    if session is None:
        get_session(session_id)  # NotFound, если такой сессии нет вовсе
        raise SessionExpired(f"session {session_id} is offline")
    return session


def unregister_session(session_id: int) -> SessionRead:
    """Graceful offline. Повторный вызов безопасен. Запись остаётся в истории."""
    repo.set_offline(session_id, _now())
    return get_session(session_id)


def expire_sessions() -> int:
    """Фиксирует offline для сессий с истёкшим lease. Возвращает, сколько закрыто."""
    return repo.mark_expired(_now())
