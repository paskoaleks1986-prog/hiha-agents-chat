from datetime import datetime

from sqlalchemy import and_, case, select, text, update

from hiha_agent_chat.db import SyncSessionFactory
from hiha_agent_chat.models import Agent, AgentSession
from hiha_agent_chat.schemas.registry import (
    AgentIn,
    AgentRead,
    SessionIn,
    SessionRead,
    SessionView,
)

_OPEN = AgentSession.ended_at.is_(None)  # не закрыта; живость дополнительно требует lease


def upsert_agent(data: AgentIn) -> tuple[AgentRead, bool]:
    """(агент, создан ли заново)."""
    with SyncSessionFactory.begin() as db:
        created = db.get(Agent, data.id) is None
        # незаданные поля (например soul) существующего агента не затираем
        agent = db.merge(Agent(**data.model_dump(exclude_unset=True)))
        db.flush()
        return AgentRead.model_validate(agent), created


def get_agent(agent_id: str) -> AgentRead | None:
    with SyncSessionFactory() as db:
        agent = db.get(Agent, agent_id)
        return AgentRead.model_validate(agent) if agent else None


def agent_order() -> list[str]:
    """id агентов в порядке регистрации: у новых номер больше, у прежних не меняется."""
    with SyncSessionFactory() as db:
        return list(db.scalars(select(Agent.id).order_by(text("rowid"))))


def list_agents() -> list[AgentRead]:
    with SyncSessionFactory() as db:
        return [AgentRead.model_validate(a) for a in db.scalars(select(Agent).order_by(Agent.id))]


def add_session(
    data: SessionIn, now: datetime, lease_until: datetime, token_hash: str | None = None
) -> SessionRead:
    with SyncSessionFactory.begin() as db:
        row = AgentSession(
            **data.model_dump(),
            started_at=now,
            last_activity_at=now,
            lease_expires_at=lease_until,
            token_hash=token_hash,
        )
        db.add(row)
        db.flush()
        return SessionRead.model_validate(row)


def set_callback(session_id: int, url: str | None) -> SessionRead | None:
    """Задаёт или снимает callback живой сессии. None — сессии нет или она закрыта."""
    with SyncSessionFactory.begin() as db:
        row = db.scalar(
            update(AgentSession)
            .where(AgentSession.id == session_id, _OPEN)
            .values(callback_url=url)
            .returning(AgentSession)
        )
        return SessionRead.model_validate(row) if row else None


def get_token_hash(session_id: int) -> str | None:
    with SyncSessionFactory() as db:
        return db.scalar(select(AgentSession.token_hash).where(AgentSession.id == session_id))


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


def session_views() -> list[SessionView]:
    with SyncSessionFactory() as db:
        rows = db.scalars(select(AgentSession).order_by(AgentSession.id))
        return [SessionView.model_validate(r) for r in rows]


def top_sessions(now: datetime, limit: int) -> list[SessionView]:
    """Для монитора: живые, среди них сначала attended, затем новые. Сортирует и режет БД."""
    online = and_(_OPEN, AgentSession.lease_expires_at > now)
    q = select(AgentSession).order_by(
        online.desc(), AgentSession.attended.desc(), AgentSession.id.desc()
    )
    with SyncSessionFactory() as db:
        return [SessionView.model_validate(r) for r in db.scalars(q.limit(limit))]


def session_view(session_id: int) -> SessionView | None:
    with SyncSessionFactory() as db:
        row = db.get(AgentSession, session_id)
        return SessionView.model_validate(row) if row else None


def list_online(now: datetime, agent_id: str | None = None) -> list[SessionRead]:
    q = select(AgentSession).where(_OPEN, AgentSession.lease_expires_at > now)
    if agent_id:
        q = q.where(AgentSession.agent_id == agent_id)
    with SyncSessionFactory() as db:
        return [SessionRead.model_validate(r) for r in db.scalars(q.order_by(AgentSession.id))]


def extend_lease(
    session_id: int, now: datetime, lease_until: datetime, alive_until: datetime, ping: bool
) -> SessionRead | None:
    """Продлевает lease живой сессии. None — сессии нет, она offline или lease уже истёк.

    Сессии с keepalive срок всегда alive_until; её ping не считается действием (last_activity_at).
    """
    until = case((AgentSession.keepalive, alive_until), else_=lease_until)
    activity = case((AgentSession.keepalive, AgentSession.last_activity_at), else_=now)
    with SyncSessionFactory.begin() as db:
        row = db.scalar(
            update(AgentSession)
            .where(AgentSession.id == session_id, _OPEN, AgentSession.lease_expires_at > now)
            .values(
                last_activity_at=activity if ping else now,
                # lease только растёт: короткий вызов не должен сокращать срок удержания письма
                lease_expires_at=case(
                    (AgentSession.lease_expires_at > until, AgentSession.lease_expires_at),
                    else_=until,
                ),
            )
            .returning(AgentSession)
        )
        return SessionRead.model_validate(row) if row else None


def revive_keepalive(now: datetime, since: datetime, until: datetime) -> int:
    """Даёт новый срок незакрытым keepalive-сессиям, истёкшим после `since`."""
    with SyncSessionFactory.begin() as db:
        return db.execute(
            update(AgentSession)
            .where(
                _OPEN,
                AgentSession.keepalive,
                AgentSession.lease_expires_at <= now,
                AgentSession.lease_expires_at > since,
            )
            .values(lease_expires_at=until)
        ).rowcount


def set_offline(session_id: int, now: datetime) -> bool:
    """Graceful offline. False — сессии нет или она уже offline."""
    with SyncSessionFactory.begin() as db:
        return bool(
            db.execute(
                update(AgentSession)
                .where(AgentSession.id == session_id, _OPEN)
                .values(ended_at=now)
            ).rowcount
        )


def mark_expired(now: datetime) -> int:
    """Переводит в offline сессии с истёкшим lease; ended_at = момент истечения."""
    with SyncSessionFactory.begin() as db:
        return db.execute(
            update(AgentSession)
            .where(_OPEN, AgentSession.lease_expires_at <= now)
            .values(ended_at=AgentSession.lease_expires_at)
        ).rowcount
