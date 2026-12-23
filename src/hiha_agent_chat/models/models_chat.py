# [!!!sqlight models!!!]
from datetime import datetime

# import engine
from sqlalchemy import (  # type: ignore
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship  # type: ignore

from .base import Base
from .enums import AttachmentKind, SessionStatus, TopicStatus


def _in(column: str, enum) -> str:
    # CHECK-условие строится из enum, чтобы значения не расходились с кодом
    return f"{column} IN ({', '.join(repr(m.value) for m in enum)})"


# AGENT BLOCK
# Agent - это абстракция в проекте представляющая специалиста, консультанта, роль
# AgentSession - это сессия конкретного Агента, которая выполняется
class Agent(Base):
    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(primary_key=True)
    role: Mapped[str] # роль в проекте, имя агента
    soul: Mapped[str | None] # личность-может быть null
    cwd: Mapped[str] # ???


class AgentSession(Base):
    """Запущенный экземпляр агента. У одного агента может быть несколько сессий одновременно."""
    __tablename__ = "agent_sessions"
    __table_args__ = (
        UniqueConstraint("id", "agent_id"),
        CheckConstraint(_in("status", SessionStatus), name="status_valid"),
        Index("session_lease", "status", "lease_expires_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # роль агента сессии
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"))
    runtime_session_id: Mapped[str | None] # id сессии во внешнем runtime (Claude Code и т.п.)
    pid: Mapped[int | None] # только справочно: online определяется статусом и lease
    status: Mapped[str] = mapped_column(default=SessionStatus.ONLINE)
    started_at: Mapped[datetime]
    last_activity_at: Mapped[datetime]
    lease_expires_at: Mapped[datetime] # после этого момента сессия считается offline
    ended_at: Mapped[datetime | None]


# CHAT BLOCK
class Topic(Base):
    '''
    Таблица обозначает Тему дискуссии
    '''
    __tablename__ = "topics"
    __table_args__ = (CheckConstraint(_in("status", TopicStatus), name="status_valid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] # имя топика не меняется после создания
    status: Mapped[str] = mapped_column(default=TopicStatus.OPEN)
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)
    closed_at: Mapped[datetime | None]


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("id", "topic_id"),
        ForeignKeyConstraint(["reply_to", "topic_id"],
                             ["messages.id", "messages.topic_id"]),
        ForeignKeyConstraint(["sender_session_id", "sender_id"],
                             ["agent_sessions.id", "agent_sessions.agent_id"]),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id"))
    reply_to: Mapped[int | None]
    sender_id: Mapped[str] = mapped_column(ForeignKey("agents.id"))
    sender_session_id: Mapped[int | None]
    text_msg: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)

    recipients: Mapped[list["Recipient"]] = relationship()
    attachments: Mapped[list["Attachment"]] = relationship()

    @property
    def agent_id(self) -> str:  # так письмо ждёт msglog.py
        return self.sender_id


class Recipient(Base):
    __tablename__ = "recipients"
    __table_args__ = (
        ForeignKeyConstraint(["session_id", "agent_id"],
                             ["agent_sessions.id", "agent_sessions.agent_id"]),
    )

    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), primary_key=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), primary_key=True)
    session_id: Mapped[int | None]
    read_at: Mapped[datetime | None]


class Attachment(Base):
    __tablename__ = "attachments"
    __table_args__ = (CheckConstraint(_in("kind", AttachmentKind), name="kind_valid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))
    kind: Mapped[str]
    target: Mapped[str]
