"""HTTP API писем и тем. Роуты переводят HTTP в вызовы core.message, правил здесь нет.

Действия от имени сессии идут под /sessions/{session_id}: так видно, какая сессия пишет и читает.
Они требуют токен этой сессии (params.Authed); чтение открыто.
"""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Query, Response

from hiha_agent_chat.core import archive as archives
from hiha_agent_chat.core import message
from hiha_agent_chat.models import TopicStatus
from hiha_agent_chat.schemas.cli import MessageOut, TopicOut
from hiha_agent_chat.schemas.message import (
    AgentContext,
    ArchiveOut,
    ClosedOut,
    CloseIn,
    DroppedOut,
    MessageIn,
    PendingOut,
    RecipientIn,
    SentOut,
    TokenStats,
    TopicIn,
    TopicPatch,
)
from hiha_agent_chat.transports.http.params import Authed, Id, OptId, Since

router = APIRouter(prefix="/api/v1", tags=["messages"])


@router.get("/archives", response_model=list[ArchiveOut])
def list_archives():
    """Архивы этой базы, свежие сверху. Имя передаётся в `?archive=` на чтении."""
    return [ArchiveOut(name=a.name, size=a.size) for a in archives.list_archives()]


@router.get("/agents/{agent_id}/context", response_model=AgentContext)
def agent_context(agent_id: str):
    """Активные темы роли для стартового контекста сессии. Только чтение, текстов писем нет."""
    return message.agent_context(agent_id)


@router.get("/topics", response_model=list[TopicOut])
def list_topics(archive: str | None = None):
    return message.list_topics(archive)


@router.get("/topics/{topic_id}", response_model=TopicOut)
def get_topic(topic_id: Id, archive: str | None = None):
    return message.get_topic(topic_id, archive)


@router.get("/messages", response_model=list[MessageOut])
def history(
    limit: int = Query(50, ge=1, le=500),
    after_id: OptId = None,
    before_id: OptId = None,
    since: Since = None,
    agent_id: str | None = None,
    topic_id: OptId = None,
    archive: str | None = None,
):
    """Журнал писем от старых к новым (последние `limit`). agent_id — отправитель или получатель."""
    return message.history(
        limit,
        archive,
        after_id=after_id,
        before_id=before_id,
        since=since,
        agent_id=agent_id,
        topic_id=topic_id,
    )


@router.get("/messages/tokens", response_model=TokenStats)
def token_stats(
    since: Since = None,
    agent_id: str | None = None,
    topic_id: OptId = None,
    archive: str | None = None,
):
    """Оценка токенов в письмах: всего или по теме, агенту, периоду (фильтры как у журнала)."""
    return message.token_stats(archive, since=since, agent_id=agent_id, topic_id=topic_id)


@router.get("/messages/{message_id}", response_model=MessageOut)
def get_message(message_id: Id):
    return message.get_message(message_id)


@router.post(
    "/sessions/{session_id}/topics", dependencies=[Authed], response_model=TopicOut, status_code=201
)
def open_topic(session_id: Id, data: TopicIn):
    """Тему открывает роль сессии; потом только она может менять статус."""
    return message.get_topic(message.open_topic(session_id, data.title, data.priority))


@router.patch(
    "/sessions/{session_id}/topics/{topic_id}", dependencies=[Authed], response_model=TopicOut
)
def update_topic(session_id: Id, topic_id: Id, data: TopicPatch):
    """Статус и приоритет меняет только роль, открывшая тему."""
    if data.status is not None:
        message.set_topic_status(session_id, topic_id, data.status)
    if data.priority is not None:
        message.set_topic_priority(session_id, topic_id, data.priority)
    return message.get_topic(topic_id)


@router.post(
    "/sessions/{session_id}/topics/{topic_id}/close",
    dependencies=[Authed],
    response_model=ClosedOut,
    status_code=201,
)
def close_with_summary(session_id: Id, topic_id: Id, data: CloseIn):
    """Автор закрывает тему итогом. Участников не уведомляет: тема закрыта, ждать нечего.

    `dropped` — вопросы, которые адресат так и не взял: теперь он их не получит.
    """
    mid = message.resolve_topic(session_id, topic_id, data.text_msg, TopicStatus(data.status))
    dropped = [DroppedOut(message_id=m, agent_id=a) for m, a in message.dropped_questions(topic_id)]
    return ClosedOut(**message.get_message(mid).model_dump(), dropped=dropped)


@router.post(
    "/sessions/{session_id}/messages",
    dependencies=[Authed],
    response_model=SentOut,
    status_code=201,
)
def send(session_id: Id, data: MessageIn):
    """Отправка. В ответе `delivery`: сколько живых сессий у каждой роли (0 — некому читать)."""
    msg_id, duplicate = message.send_once(
        session_id,
        data.to,
        data.text_msg,
        to_sessions=data.to_sessions,
        listeners=data.listeners,
        topic_id=data.topic_id,
        reply_to=data.reply_to,
        files=data.files,
        links=data.links,
    )
    sent = message.get_message(msg_id)
    return SentOut(
        **sent.model_dump(), delivery=message.delivery_status(msg_id), duplicate=duplicate
    )


@router.delete(
    "/sessions/{session_id}/messages/{message_id}/recipients/{role}",
    dependencies=[Authed],
    response_model=MessageOut,
)
def remove_recipient(session_id: Id, message_id: Id, role: str):
    """Отправитель убирает получателя, пока тот не взял письмо."""
    return message.remove_recipient(session_id, message_id, role)


@router.post(
    "/sessions/{session_id}/messages/{message_id}/recipients",
    dependencies=[Authed],
    response_model=SentOut,
    status_code=201,
)
def add_recipient(session_id: Id, message_id: Id, data: RecipientIn):
    """Отправитель добавляет получателя. Текст опубликованного письма не меняется."""
    message.add_recipient(session_id, message_id, data.agent_id, data.listener)
    sent = message.get_message(message_id)
    return SentOut(**sent.model_dump(), delivery=message.delivery_status(message_id))


@router.post("/sessions/{session_id}/inbox", dependencies=[Authed], response_model=MessageOut)
def take_next(session_id: Id, topic_id: OptId = None):
    """Берёт следующее письмо (FIFO) и закрепляет за сессией. 204 — писем нет.

    Это POST, потому что вызов меняет состояние: письмо переходит к сессии.
    """
    msg = message.inbox(session_id, topic_id)
    if msg is None:
        return Response(status_code=204)  # писем нет; тела у ответа нет
    return msg


def _pending_out(queue: dict[int, tuple[int, int]]) -> list[PendingOut]:
    full = message.full_topics(list(queue))
    return [
        PendingOut(topic_id=t, count=count, last_message_id=newest, full=t in full)
        for t, (count, newest) in sorted(queue.items())
    ]


@router.get(
    "/sessions/{session_id}/pending", dependencies=[Authed], response_model=list[PendingOut]
)
def pending(session_id: Id):
    """Сколько писем ждёт сессию по темам. Ничего не закрепляет."""
    return _pending_out(message.pending_state(session_id))


@router.get("/sessions/{session_id}/wait", dependencies=[Authed], response_model=list[PendingOut])
async def wait(session_id: Id, timeout: Annotated[int, Query(ge=1, le=60)] = 30):
    """Long-poll: ждёт, пока у свободной сессии появится письмо. 204 — не дождались.

    Вызов не закрепляет письмо (его берёт `inbox`). Lease продлевается один раз при входе в
    ожидание (оно не дольше 60 с, меньше любого срока сессии), дальше цикл только читает очередь.
    Занятая сессия (держит письмо) ничего не ждёт: ответ придёт после её ответа в тему.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    touch = True
    while True:
        queue = await asyncio.to_thread(message.wait_state, session_id, touch)
        touch = False
        if queue:
            return await asyncio.to_thread(_pending_out, queue)
        if loop.time() >= deadline:
            return Response(status_code=204)
        await asyncio.sleep(min(1.0, max(0.0, deadline - loop.time())))
