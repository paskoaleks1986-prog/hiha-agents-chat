from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, selectinload

from models import Agent, AgentSession, Attachment, Db, Message, Recipient, Topic

TTL = timedelta(minutes=30)


# --- агенты и сессии ---

def add_agent(agent_id: str, role: str, soul: str, cwd: str) -> None:
    """Создаёт агента или обновляет существующего."""
    with Db.begin() as db:
        db.merge(Agent(id=agent_id, role=role, soul=soul, cwd=cwd))


def _touch(db: Session, agent_id: str) -> AgentSession:
    now = datetime.now()
    last = db.scalar(
        select(AgentSession)
        .where(AgentSession.agent_id == agent_id)
        .order_by(AgentSession.id.desc())
        .limit(1)
    )
    if last and last.ended_at is None:
        if now < last.last_activity_at + TTL:
            last.last_activity_at = now
            return last
        last.ended_at = last.last_activity_at + TTL
        db.flush()  # сначала закрыть старую: открытая может быть только одна
    new = AgentSession(
        agent_id=agent_id,
        claude_session_id=last.claude_session_id if last else None,
        started_at=now,
        last_activity_at=now,
    )
    db.add(new)
    db.flush()  # чтобы появился new.id
    return new


def touch(agent_id: str) -> AgentSession:
    """Продлевает активную сессию или открывает новую."""
    with Db.begin() as db:
        return _touch(db, agent_id)


def set_claude_session(session_id: int, claude_session_id: str) -> None:
    with Db.begin() as db:
        db.get_one(AgentSession, session_id).claude_session_id = claude_session_id


# --- темы ---

def create_topic(title: str) -> int:
    with Db.begin() as db:
        topic = Topic(title=title)
        db.add(topic)
        db.flush()
        return topic.id


def set_status(topic_id: int, status: str) -> None:
    with Db.begin() as db:
        topic = db.get_one(Topic, topic_id)
        topic.status = status
        topic.closed_at = datetime.now() if status in ("resolved", "closed") else None


# --- письма ---

def send(
    sender_id: str,
    to: Sequence[str],
    text_msg: str,
    *,
    topic_id: int | None = None,
    reply_to: int | None = None,
    files: Sequence[str] = (),
    links: Sequence[str] = (),
) -> int:
    """Новой цепочке нужен topic_id, ответу хватает reply_to."""
    with Db.begin() as db:
        if reply_to is not None:
            topic_id = db.get_one(Message, reply_to).topic_id
        msg = Message(
            topic_id=topic_id,
            reply_to=reply_to,
            sender_id=sender_id,
            sender_session_id=_touch(db, sender_id).id,
            text_msg=text_msg,
            recipients=[Recipient(agent_id=a) for a in to],
            attachments=[Attachment(kind="file", target=f) for f in files]
            + [Attachment(kind="web", target=u) for u in links],
        )
        db.add(msg)
        db.flush()
        return msg.id


def inbox(agent_id: str) -> list[Message]:
    """Отдаёт непрочитанные письма и помечает их прочитанными."""
    unread = (Recipient.agent_id == agent_id, Recipient.read_at.is_(None))
    with Db.begin() as db:
        if db.scalar(select(Recipient.message_id).where(*unread).limit(1)) is None:
            return []  # пустой опрос не должен продлевать сессию
        session_id = _touch(db, agent_id).id
        ids = db.scalars(
            update(Recipient)
            .where(*unread)
            .values(read_at=datetime.now(), session_id=session_id)
            .returning(Recipient.message_id)
        ).all()
        return list(db.scalars(
            select(Message)
            .where(Message.id.in_(ids))
            .options(selectinload(Message.attachments))
            .order_by(Message.id)
        ))


# --- просмотр ---

def fetch(
    *,
    limit: int | None = None,
    after_id: int | None = None,
    before_id: int | None = None,
    since: datetime | None = None,
    agent_id: str | None = None,
) -> list[Message]:
    """Лог для CLI, от старых к новым."""
    q = select(Message)
    if after_id is not None:
        q = q.where(Message.id > after_id)
    if before_id is not None:
        q = q.where(Message.id < before_id)
    if since is not None:
        q = q.where(Message.created_at >= since)
    if agent_id is not None:  # и отправленные, и полученные
        q = q.where(or_(
            Message.sender_id == agent_id,
            Message.recipients.any(Recipient.agent_id == agent_id),
        ))
    with Db() as db:
        rows = db.scalars(q.order_by(Message.id.desc()).limit(limit)).all()
    return list(reversed(rows))


def tree(topic_id: int) -> list[tuple[int, Message]]:
    """Письма темы в порядке дерева: (глубина, письмо)."""
    with Db() as db:
        rows = db.scalars(
            select(Message)
            .where(Message.topic_id == topic_id)
            .options(selectinload(Message.recipients))
            .order_by(Message.id)
        ).all()
    children = defaultdict(list)
    for m in rows:
        children[m.reply_to].append(m)

    result, stack = [], [(0, m) for m in reversed(children[None])]
    while stack:  # без рекурсии: длинный пинг-понг не упрётся в лимит Python
        depth, m = stack.pop()
        result.append((depth, m))
        stack.extend((depth + 1, c) for c in reversed(children[m.id]))
    return result


####
# import query

def print_tree(topic_id: int) -> None:
    for depth, m in query.tree(topic_id):
        branch = "   " * (depth - 1) + "└─ " if depth else ""
        to = ", ".join(r.agent_id for r in m.recipients)
        print(f"{branch}#{m.id} {m.sender_id} → {to}: {m.text_msg[:60]}")



for MCP
# --- для MCP ---

def register(agent_id: str, cwd: str, claude_session_id: str | None = None) -> None:
    """Старт агента: заводит его, если нет, и открывает или продлевает сессию."""
    with Db.begin() as db:
        if db.get(Agent, agent_id) is None:  # role и soul существующего не трогаем
            db.add(Agent(id=agent_id, role="", soul="", cwd=cwd))
            db.flush()
        session = _touch(db, agent_id)
        if claude_session_id:
            session.claude_session_id = claude_session_id


def newest_unread(agent_id: str) -> tuple[int, str] | None:
    """(id, отправитель) самого нового непрочитанного письма. Ничего не помечает."""
    with Db() as db:
        row = db.execute(
            select(Message.id, Message.sender_id)
            .join(Message.recipients)
            .where(Recipient.agent_id == agent_id, Recipient.read_at.is_(None))
            .order_by(Message.id.desc())
            .limit(1)
        ).first()
    return (row.id, row.sender_id) if row else None
