# [!!!sqlight models!!!]
from datetime import datetime
# import engine

from sqlalchemy import (CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, # type: ignore
                        UniqueConstraint, text) 
from sqlalchemy.orm import Mapped, mapped_column, relationship # type: ignore

from db import sync_engine
from .base import Base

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
    __tablename__ = "agent_sessions"
    __table_args__ = (
        UniqueConstraint("id", "agent_id"),
        Index("one_active_session", "agent_id", unique=True,
              sqlite_where=text("ended_at IS NULL"),
              postgresql_where=text("ended_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # роль агента сессии
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"))
    session_id: Mapped[str | None] # сессия агента
    started_at: Mapped[datetime]
    last_activity_at: Mapped[datetime]
    ended_at: Mapped[datetime | None]


# CHAT BLOCK
class Topic(Base):
    '''
    Таблица обозначает Тему дискуссии
    '''
    __tablename__ = "topics"
    __table_args__ = (CheckConstraint(
        "status IN ('open', 'in_progress', 'postponed', 'resolved', 'closed')"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] # имя топика не меняется после создания
    status: Mapped[str] = mapped_column(default="open")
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
    __table_args__ = (CheckConstraint("kind IN ('file', 'web')"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))
    kind: Mapped[str]
    target: Mapped[str]

def __create_chat_models():
    Base.metadata.create_all(bind=sync_engine)
