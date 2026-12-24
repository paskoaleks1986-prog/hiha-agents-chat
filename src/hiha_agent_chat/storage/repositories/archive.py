"""SQL архивации: подсчёты, цельная копия базы и удаление завершённых тем из рабочей."""

import sqlite3
from datetime import datetime
from pathlib import Path

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import OperationalError

from hiha_agent_chat.db import SyncSessionFactory, sync_engine
from hiha_agent_chat.errors import StorageError, log
from hiha_agent_chat.models import AgentSession, Attachment, Message, Recipient, Topic
from hiha_agent_chat.models.enums import TOPIC_FINAL_STATUSES

_CHUNK = 500  # тем за один DELETE: у SQLite предел на число параметров


def counts() -> tuple[int, int, int]:
    """(писем всего, писем в завершённых темах, завершённых тем)."""
    final = Topic.status.in_(TOPIC_FINAL_STATUSES)
    with SyncSessionFactory() as db:
        total = db.scalar(select(func.count(Message.id)))
        done = db.scalar(
            select(func.count(Message.id)).join(Topic, Topic.id == Message.topic_id).where(final)
        )
        topics = db.scalar(select(func.count(Topic.id)).where(final))
    return total, done, topics


def finished_topics(limit: int) -> list[tuple[int, str, str]]:
    """(id, название, статус) завершённых тем — тех, что уедут в архив."""
    q = select(Topic.id, Topic.title, Topic.status).where(Topic.status.in_(TOPIC_FINAL_STATUSES))
    with SyncSessionFactory() as db:
        return [tuple(row) for row in db.execute(q.order_by(Topic.id).limit(limit))]


def marks() -> tuple[list[int], int, int]:
    """Что брать в архив: (id завершённых тем, последний id письма, последний id сессии)."""
    with SyncSessionFactory() as db:
        ids = list(db.scalars(select(Topic.id).where(Topic.status.in_(TOPIC_FINAL_STATUSES))))
        last_message = db.scalar(select(func.coalesce(func.max(Message.id), 0)))
        last_session = db.scalar(select(func.coalesce(func.max(AgentSession.id), 0)))
    return ids, last_message, last_session


def snapshot(target: Path, expected_messages: int) -> None:
    """Цельная копия базы в один файл (VACUUM INTO не мешает пишущим) с проверкой.

    Имя архива файл получает только после проверки: прерванная копия не попадёт в список.
    """
    part = target.with_name(target.name + ".part")
    part.unlink(missing_ok=True)
    try:
        with sync_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text("VACUUM INTO :path"), {"path": str(part)})
        copy = sqlite3.connect(f"{part.as_uri()}?mode=ro", uri=True)
        try:
            ok = copy.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            stored = copy.execute("SELECT count(*) FROM messages").fetchone()[0]
        finally:
            copy.close()
        if not ok or stored < expected_messages:
            raise StorageError("Archive copy failed the check; nothing was removed")
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)


def purge(topic_ids: list[int], last_message: int, last_session: int, now: datetime):
    """Удаляет темы, уже лежащие в копии. Возвращает (удалённые темы [(id, название)], писем, сессий).

    Одна транзакция. Тему, которую после копирования открыли снова или в которую дописали,
    не трогаем: в архиве нет этих изменений.
    """
    removed: list[tuple[int, str]] = []
    removed_messages = 0
    with SyncSessionFactory.begin() as db:
        # первая команда — запись: берём блокировку и дальше видим неизменную базу
        db.execute(update(Topic).where(Topic.id == -1).values(title=Topic.title))
        changed = set(db.scalars(select(Message.topic_id).where(Message.id > last_message)))
        for start in range(0, len(topic_ids), _CHUNK):
            rows = db.execute(
                select(Topic.id, Topic.title).where(
                    Topic.id.in_(topic_ids[start : start + _CHUNK]),
                    Topic.status.in_(TOPIC_FINAL_STATUSES),
                    Topic.id.not_in(changed),
                )
            ).all()
            chunk = [row.id for row in rows]
            removed += [(row.id, row.title) for row in rows]
            messages = select(Message.id).where(Message.topic_id.in_(chunk))
            db.execute(delete(Attachment).where(Attachment.message_id.in_(messages)))
            db.execute(delete(Recipient).where(Recipient.message_id.in_(messages)))
            removed_messages += db.execute(
                delete(Message).where(Message.topic_id.in_(chunk))
            ).rowcount
            db.execute(delete(Topic).where(Topic.id.in_(chunk)))
        # мёртвые сессии, на которые больше ничего не ссылается
        removed_sessions = db.execute(
            delete(AgentSession).where(
                AgentSession.id <= last_session,
                (AgentSession.ended_at.is_not(None)) | (AgentSession.lease_expires_at <= now),
                AgentSession.id.not_in(select(Message.sender_session_id)),
                AgentSession.id.not_in(
                    select(Recipient.session_id).where(Recipient.session_id.is_not(None))
                ),
            )
        ).rowcount
    return removed, removed_messages, removed_sessions


def compact() -> bool:
    """Отдаёт освободившееся место диску. False — база занята, это не ошибка."""
    try:
        with sync_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text("VACUUM"))
            conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    except OperationalError as exc:
        log.warning("Cannot compact the database now: %s", exc.orig)
        return False
    return True
