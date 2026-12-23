from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from hiha_agent_chat.clock import utcnow
from hiha_agent_chat.db import SyncSessionFactory
from hiha_agent_chat.models import Agent, AgentSession
from hiha_agent_chat.models.enums import SessionStatus
from hiha_agent_chat.schemas.cli import AgentOut

TTL = timedelta(minutes=30)  # старая схема touch; lease реестра — в core/registry.py


def add_agent(agent_id: str, role: str, soul: str | None, cwd: str) -> None:
    """Создаёт агента или обновляет существующего."""
    with SyncSessionFactory.begin() as db:
        db.merge(Agent(id=agent_id, role=role, soul=soul, cwd=cwd))


def touch_in(db: Session, agent_id: str) -> AgentSession:
    """touch внутри уже открытой транзакции."""
    now = utcnow()
    last = db.scalar(
        select(AgentSession)
        .where(AgentSession.agent_id == agent_id)
        .order_by(AgentSession.id.desc())
        .limit(1)
    )
    if last and last.ended_at is None:
        if now < last.last_activity_at + TTL:
            last.last_activity_at = now
            last.lease_expires_at = now + TTL
            return last
        last.ended_at = last.last_activity_at + TTL
        last.status = SessionStatus.OFFLINE
        db.flush()  # сначала закрыть старую: открытая может быть только одна
    new = AgentSession(
        agent_id=agent_id,
        runtime_session_id=last.runtime_session_id if last else None,
        started_at=now,
        last_activity_at=now,
        lease_expires_at=now + TTL,
    )
    db.add(new)
    db.flush()  # чтобы появился new.id
    return new


def touch(agent_id: str) -> AgentSession:
    """Продлевает активную сессию или открывает новую."""
    with SyncSessionFactory.begin() as db:
        return touch_in(db, agent_id)


def set_runtime_session(session_id: int, runtime_session_id: str) -> None:
    with SyncSessionFactory.begin() as db:
        db.get_one(AgentSession, session_id).runtime_session_id = runtime_session_id


def register(agent_id: str, cwd: str, runtime_session_id: str | None = None) -> None:
    """Старт агента (для MCP): заводит его, если нет, и открывает или продлевает сессию."""
    with SyncSessionFactory.begin() as db:
        if db.get(Agent, agent_id) is None:  # role и soul существующего не трогаем
            db.add(Agent(id=agent_id, role="", soul="", cwd=cwd))
            db.flush()
        session = touch_in(db, agent_id)
        if runtime_session_id:
            session.runtime_session_id = runtime_session_id


def agents() -> list[AgentOut]:
    with SyncSessionFactory() as db:
        return [AgentOut.model_validate(a) for a in db.scalars(select(Agent).order_by(Agent.id))]
