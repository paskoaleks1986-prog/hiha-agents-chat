from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import or_, select, update
from sqlalchemy.orm import selectinload

from hiha_agent_chat.clock import utcnow
from hiha_agent_chat.db import SyncSessionFactory
from hiha_agent_chat.models import Attachment, Message, Recipient, Topic
from hiha_agent_chat.models.enums import TOPIC_FINAL_STATUSES, AttachmentKind, TopicStatus
from hiha_agent_chat.schemas.cli import MessageOut, TopicOut
from hiha_agent_chat.storage.repositories.agent_and_session import touch_in

_LOAD = (selectinload(Message.recipients), selectinload(Message.attachments))


# --- темы ---


def create_topic(title: str) -> int:
    with SyncSessionFactory.begin() as db:
        topic = Topic(title=title)
        db.add(topic)
        db.flush()
        return topic.id


def set_status(topic_id: int, status: TopicStatus) -> None:
    with SyncSessionFactory.begin() as db:
        topic = db.get_one(Topic, topic_id)
        topic.status = status
        topic.closed_at = utcnow() if status in TOPIC_FINAL_STATUSES else None


def topics() -> list[TopicOut]:
    with SyncSessionFactory() as db:
        return [
            TopicOut.model_validate(t) for t in db.scalars(select(Topic).order_by(Topic.id.desc()))
        ]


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
    with SyncSessionFactory.begin() as db:
        if reply_to is not None:
            topic_id = db.get_one(Message, reply_to).topic_id
        msg = Message(
            topic_id=topic_id,
            reply_to=reply_to,
            sender_id=sender_id,
            sender_session_id=touch_in(db, sender_id).id,
            text_msg=text_msg,
            recipients=[Recipient(agent_id=a) for a in to],
            attachments=[Attachment(kind=AttachmentKind.FILE, target=f) for f in files]
            + [Attachment(kind=AttachmentKind.WEB, target=u) for u in links],
        )
        db.add(msg)
        db.flush()
        return msg.id


def inbox(agent_id: str) -> list[MessageOut]:
    """Отдаёт непрочитанные письма и помечает их прочитанными."""
    unread = (Recipient.agent_id == agent_id, Recipient.read_at.is_(None))
    with SyncSessionFactory.begin() as db:
        if db.scalar(select(Recipient.message_id).where(*unread).limit(1)) is None:
            return []  # пустой опрос не должен продлевать сессию
        session_id = touch_in(db, agent_id).id
        ids = db.scalars(
            update(Recipient)
            .where(*unread)
            .values(read_at=utcnow(), session_id=session_id)
            .returning(Recipient.message_id)
            .execution_options(synchronize_session=False)
        ).all()
        rows = db.scalars(
            select(Message).where(Message.id.in_(ids)).options(*_LOAD).order_by(Message.id)
        )
        return [MessageOut.model_validate(m) for m in rows]


def newest_unread(agent_id: str) -> tuple[int, str] | None:
    """(id, отправитель) самого нового непрочитанного письма. Ничего не помечает."""
    with SyncSessionFactory() as db:
        row = db.execute(
            select(Message.id, Message.sender_id)
            .join(Message.recipients)
            .where(Recipient.agent_id == agent_id, Recipient.read_at.is_(None))
            .order_by(Message.id.desc())
            .limit(1)
        ).first()
    return (row.id, row.sender_id) if row else None


# --- просмотр ---


def fetch(
    *,
    limit: int | None = None,
    after_id: int | None = None,
    before_id: int | None = None,
    since: datetime | None = None,
    agent_id: str | None = None,
    topic_id: int | None = None,
) -> list[MessageOut]:
    """Лог для CLI и монитора, от старых к новым."""
    q = select(Message).options(*_LOAD)
    if after_id is not None:
        q = q.where(Message.id > after_id)
    if before_id is not None:
        q = q.where(Message.id < before_id)
    if since is not None:
        q = q.where(Message.created_at >= since)
    if topic_id is not None:
        q = q.where(Message.topic_id == topic_id)
    if agent_id is not None:  # и отправленные, и полученные
        q = q.where(
            or_(
                Message.sender_id == agent_id,
                Message.recipients.any(Recipient.agent_id == agent_id),
            )
        )
    with SyncSessionFactory() as db:
        rows = db.scalars(q.order_by(Message.id.desc()).limit(limit)).all()
        return [MessageOut.model_validate(m) for m in reversed(rows)]


def as_tree(messages: list[MessageOut], newest_first: bool = False) -> list[tuple[int, MessageOut]]:
    """Письма в порядке дерева ответов: (глубина, письмо). Ветки упорядочены по свежести."""
    ids = {m.id for m in messages}
    children = defaultdict(list)
    roots = []
    for m in sorted(messages, key=lambda m: m.id):
        if m.reply_to in ids:
            children[m.reply_to].append(m)
        else:
            roots.append(m)  # ответ на письмо вне выборки считаем началом ветки

    # свежесть ветки = максимальный id в ней (ответ всегда новее родителя)
    latest = {m.id: m.id for m in messages}
    for m in sorted(messages, key=lambda m: m.id, reverse=True):
        if m.reply_to in ids:
            latest[m.reply_to] = max(latest[m.reply_to], latest[m.id])
    roots.sort(key=lambda m: latest[m.id], reverse=newest_first)

    result, stack = [], [(0, m) for m in reversed(roots)]
    while stack:  # без рекурсии: длинный пинг-понг не упрётся в лимит Python
        depth, m = stack.pop()
        result.append((depth, m))
        stack.extend((depth + 1, c) for c in reversed(children[m.id]))
    return result
