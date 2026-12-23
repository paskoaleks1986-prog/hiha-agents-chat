from datetime import datetime

from sqlalchemy import select, update

from hiha_agent_chat.db import SyncSessionFactory
from hiha_agent_chat.models import Agent, AgentSession, SessionStatus
from hiha_agent_chat.schemas.registry import AgentIn, AgentRead, SessionIn, SessionRead

_ONLINE = AgentSession.status == SessionStatus.ONLINE


def upsert_agent(data: AgentIn) -> AgentRead:
    with SyncSessionFactory.begin() as db:
        agent = db.merge(Agent(**data.model_dump()))
        db.flush()
        return AgentRead.model_validate(agent)


def get_agent(agent_id: str) -> AgentRead | None:
    with SyncSessionFactory() as db:
        agent = db.get(Agent, agent_id)
        return AgentRead.model_validate(agent) if agent else None


def list_agents() -> list[AgentRead]:
    with SyncSessionFactory() as db:
        return [AgentRead.model_validate(a) for a in db.scalars(select(Agent).order_by(Agent.id))]


def add_session(data: SessionIn, now: datetime, lease_until: datetime) -> SessionRead:
    with SyncSessionFactory.begin() as db:
        row = AgentSession(
            **data.model_dump(), started_at=now, last_activity_at=now, lease_expires_at=lease_until
        )
        db.add(row)
        db.flush()
        return SessionRead.model_validate(row)


def get_session(session_id: int) -> SessionRead | None:
    with SyncSessionFactory() as db:
        row = db.get(AgentSession, session_id)
        return SessionRead.model_validate(row) if row else None


def list_sessions(agent_id: str | None = None) -> list[SessionRead]:
    q = select(AgentSession).order_by(AgentSession.id)
    if agent_id:
        q = q.where(AgentSession.agent_id == agent_id)
    with SyncSessionFactory() as db:
        return [SessionRead.model_validate(r) for r in db.scalars(q)]


def list_online(now: datetime, agent_id: str | None = None) -> list[SessionRead]:
    q = select(AgentSession).where(_ONLINE, AgentSession.lease_expires_at > now)
    if agent_id:
        q = q.where(AgentSession.agent_id == agent_id)
    with SyncSessionFactory() as db:
        return [SessionRead.model_validate(r) for r in db.scalars(q.order_by(AgentSession.id))]


def extend_lease(session_id: int, now: datetime, lease_until: datetime) -> SessionRead | None:
    """Продлевает lease живой сессии. None — сессии нет, она offline или lease уже истёк."""
    with SyncSessionFactory.begin() as db:
        row = db.scalar(
            update(AgentSession)
            .where(AgentSession.id == session_id, _ONLINE, AgentSession.lease_expires_at > now)
            .values(last_activity_at=now, lease_expires_at=lease_until)
            .returning(AgentSession)
        )
        return SessionRead.model_validate(row) if row else None


def set_offline(session_id: int, now: datetime) -> bool:
    """Graceful offline. False — сессии нет или она уже offline."""
    with SyncSessionFactory.begin() as db:
        return bool(
            db.execute(
                update(AgentSession)
                .where(AgentSession.id == session_id, _ONLINE)
                .values(status=SessionStatus.OFFLINE, ended_at=now)
            ).rowcount
        )


def mark_expired(now: datetime) -> int:
    """Переводит в offline сессии с истёкшим lease; ended_at = момент истечения."""
    with SyncSessionFactory.begin() as db:
        return db.execute(
            update(AgentSession)
            .where(_ONLINE, AgentSession.lease_expires_at <= now)
            .values(status=SessionStatus.OFFLINE, ended_at=AgentSession.lease_expires_at)
        ).rowcount
