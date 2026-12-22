import os
from datetime import datetime

from sqlalchemy import (CheckConstraint, ForeignKey, ForeignKeyConstraint, Index,
                        UniqueConstraint, create_engine, event, text)
from sqlalchemy.orm import (DeclarativeBase, Mapped, mapped_column, relationship,
                            sessionmaker)

engine = create_engine(os.getenv("HANDOFF_DB", "sqlite:///handoff.db"))
Db = sessionmaker(engine, expire_on_commit=False)

if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def _fk_on(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")


class Base(DeclarativeBase):
    pass


class Agent(Base):
    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(primary_key=True)
    role: Mapped[str]
    soul: Mapped[str]
    cwd: Mapped[str]


class AgentSession(Base):
    __tablename__ = "agent_sessions"
    __table_args__ = (
        UniqueConstraint("id", "agent_id"),
        Index("one_active_session", "agent_id", unique=True,
              sqlite_where=text("ended_at IS NULL"),
              postgresql_where=text("ended_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"))
    claude_session_id: Mapped[str | None]
    started_at: Mapped[datetime]
    last_activity_at: Mapped[datetime]
    ended_at: Mapped[datetime | None]


class Topic(Base):
    __tablename__ = "topics"
    __table_args__ = (CheckConstraint(
        "status IN ('open', 'in_progress', 'postponed', 'resolved', 'closed')"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]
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


Base.metadata.create_all(engine)