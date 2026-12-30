"""Письма и темы от имени сессии: политика поверх репозитория чата.

Что здесь: любой вызов живой сессии продлевает её lease, обычная сессия с письмом на руках
живёт до claim_hold_seconds (у MCP-сессии с keepalive срок свой), роль для темы берётся из сессии.
Что в репозитории: проверки, которым нужна одна транзакция с записью (получатели, тема,
статус темы, закрытая сессия).
"""

from collections import defaultdict
from datetime import UTC, timedelta

from hiha_agent_chat.config import get_settings
from hiha_agent_chat.core import archive as archives
from hiha_agent_chat.core import notify, registry
from hiha_agent_chat.models import TopicPriority, TopicStatus
from hiha_agent_chat.schemas.cli import MessageOut, MessageView, TopicOut, TopicView
from hiha_agent_chat.schemas.message import AgentContext, DeliveryOut, TokenStats
from hiha_agent_chat.storage.repositories import chat


def _hold() -> timedelta:
    return timedelta(seconds=get_settings().registry.claim_hold_seconds)


def _limit() -> int:
    return get_settings().registry.topic_message_limit


def _per_role() -> int:
    return get_settings().registry.topic_sessions_per_role


def open_topic(session_id: int, title: str, priority: TopicPriority = TopicPriority.NORMAL) -> int:
    """Тему открывает роль сессии; потом только она может менять её статус."""
    role = registry.heartbeat(session_id).agent_id
    return chat.create_topic(title, opened_by=role, priority=priority, session_id=session_id)


def set_topic_status(session_id: int, topic_id: int, status: TopicStatus) -> None:
    role = registry.heartbeat(session_id).agent_id
    chat.set_status(topic_id, status, by=role)


def set_topic_priority(session_id: int, topic_id: int, priority: TopicPriority) -> None:
    role = registry.heartbeat(session_id).agent_id
    chat.set_priority(topic_id, priority, by=role)


def resolve_topic(
    session_id: int, topic_id: int, text_msg: str, status: TopicStatus = TopicStatus.RESOLVED
) -> int:
    """Автор закрывает свою тему письмом-итогом. Возвращает id итога. Никого не уведомляет."""
    registry.heartbeat(session_id)
    return chat.close_with_summary(session_id, topic_id, text_msg, status, _per_role())


def dropped_questions(topic_id: int) -> list[tuple[int, str]]:
    """Вопросы закрытой темы, которые адресат не успел взять: [(письмо, роль)]."""
    return chat.dropped_questions(topic_id)


def close_topic(topic_id: int) -> None:
    """Оператор закрывает любую тему (забытую, зациклившуюся). Агенты — только через статус."""
    chat.close_topic(topic_id)


def send(session_id: int, to: list[str], text_msg: str, **kwargs) -> int:
    """Письмо от сессии. kwargs: topic_id, reply_to, files, links, to_sessions."""
    return _send(session_id, to, text_msg, False, **kwargs)[0]


def send_once(session_id: int, to: list[str], text_msg: str, **kwargs) -> tuple[int, bool]:
    """Как send, но повтор того же запроса не создаёт копию. (id письма, был ли это повтор)."""
    return _send(session_id, to, text_msg, True, **kwargs)


def _send(session_id, to, text_msg, dedupe, **kwargs) -> tuple[int, bool]:
    registry.heartbeat(session_id)  # закрытая или просроченная сессия получит SessionExpired
    message_id, repeated = chat.send_checked(
        session_id, to, text_msg, limit=_limit(), dedupe=dedupe, per_role=_per_role(), **kwargs
    )
    if not repeated:  # получатели берём из письма: ответ мог закрепиться за сессией
        msg = chat.get_message(message_id)
        notify.notify_new_mail(
            [r.agent_id for r in msg.recipients if r.session_id is None],
            [r.session_id for r in msg.recipients if r.session_id is not None],
        )
    return message_id, repeated


def add_recipient(session_id: int, message_id: int, role: str, listener: bool = False) -> None:
    """Отправитель зовёт в разговор ещё одну роль, не переписывая письмо."""
    sender = registry.heartbeat(session_id).agent_id
    chat.add_recipient(message_id, role, by=sender, session_id=session_id, listener=listener)
    notify.notify_new_mail([role], [])


def delivery_status(message_id: int) -> list[DeliveryOut]:
    """Кто прочитает письмо сейчас. Нет живых сессий — письмо ждёт, но отправитель об этом знает."""
    result = []
    msg = chat.get_message(message_id)
    limit = _limit()
    if limit and chat.token_stats(topic_id=msg.topic_id)[1] >= limit:
        opener = chat.get_topic(msg.topic_id).opened_by
        warning = (
            f"Topic {msg.topic_id} reached the limit of {limit} messages: only {opener!r}, who "
            "opened it, still receives its letters and must close it with a summary"
        )
        online = len(registry.list_online_sessions(opener))
        return [
            DeliveryOut(
                agent_id=r.agent_id,
                online_sessions=online if r.agent_id == opener else 0,
                warning=warning,
            )
            for r in msg.recipients
        ]
    for rec in msg.recipients:
        if rec.session_id is not None:  # назначено или уже взято конкретной сессией
            alive = registry.get_session(rec.session_id).status == "online"
            warning = None if alive else f"Session {rec.session_id} is offline"
            result.append(
                DeliveryOut(agent_id=rec.agent_id, online_sessions=int(alive), warning=warning)
            )
            continue
        # сам отправитель своё письмо не получит, читателем не считается
        online = sum(
            s.id != msg.sender_session_id for s in registry.list_online_sessions(rec.agent_id)
        )
        other = "other " if rec.agent_id == msg.sender_id else ""
        warning = (
            None if online else f"No {other}active sessions of {rec.agent_id!r}: the message waits"
        )
        # в своей теме мест роли нет: коллеги по роли письмо не получат, пока я в ней
        if other and online and _per_role() and rec.need_answer:
            holders = chat.seats(msg.topic_id, rec.agent_id)
            if msg.sender_session_id in holders and len(holders) >= _per_role():
                warning = (
                    f"Role {rec.agent_id!r} is represented in this topic by you: the message waits "
                    "until your session ends; open another topic for a colleague"
                )
        result.append(DeliveryOut(agent_id=rec.agent_id, online_sessions=online, warning=warning))
    return result


def remove_recipient(session_id: int, message_id: int, role: str) -> MessageOut:
    """Отправитель убирает получателя, пока тот не взял письмо (например, некому читать)."""
    sender = registry.heartbeat(session_id).agent_id
    chat.remove_recipient(message_id, role, by=sender)
    return chat.get_message(message_id)


def _counts(queue: dict[int, tuple[int, int]]) -> dict[int, int]:
    return {topic_id: count for topic_id, (count, _) in queue.items()}


def wait_ready(session_id: int, touch: bool = True) -> dict[int, int] | None:
    """Есть ли что-то для сессии, которая свободна: число писем по темам. См. wait_state."""
    queue = wait_state(session_id, touch)
    return _counts(queue) if queue else None


def wait_state(session_id: int, touch: bool = True) -> dict[int, tuple[int, int]] | None:
    """Очередь свободной сессии (см. chat.queue_state). Занятая сессия ничего не ждёт (None).

    touch=True продлевает lease. Long-poll делает это один раз при входе в ожидание, повторные
    проверки в цикле (touch=False) только читают: запись на каждом проходе не нужна.
    Ожидание — не действие keepalive-сессии: в него по кругу входит канал, а не агент.
    """
    if touch:
        registry.heartbeat(session_id, ping=True)
    if chat.holds_claim(session_id, _hold(), _limit(), _per_role()):
        return None
    return chat.queue_state(session_id, _hold(), _limit(), _per_role()) or None


def inbox(session_id: int, topic_id: int | None = None) -> MessageOut | None:
    """Следующее письмо сессии (FIFO). Пока она его держит, lease не короче claim_hold_seconds."""
    registry.heartbeat(session_id)
    msg = chat.inbox(session_id, topic_id, _hold(), _limit(), _per_role())
    if msg is not None:
        registry.heartbeat(session_id, holding=True)
    return msg


def pending(session_id: int) -> dict[int, int]:
    """Сколько писем ждёт сессию по темам. Ничего не закрепляет."""
    return _counts(pending_state(session_id))


def pending_state(session_id: int) -> dict[int, tuple[int, int]]:
    """Как pending, но с id самого нового ждущего письма темы."""
    registry.heartbeat(session_id)
    return chat.queue_state(session_id, _hold(), _limit(), _per_role())


def full_topics(topic_ids: list[int]) -> set[int]:
    """Темы, набравшие лимит писем: ответов в них больше не будет."""
    return chat.full_topics(topic_ids, _limit())


# --- чтение без сессии (журнал, список тем) ---

CONTEXT_TOPICS = 10  # столько тем уходит в стартовый контекст; остальные видны числом


def agent_context(agent_id: str) -> AgentContext:
    """Стартовый контекст роли: её активные темы без текстов писем.

    Только читает: lease не продлевает и писем не закрепляет, поэтому вызывать можно без сессии.
    """
    agent = registry.get_agent(agent_id)
    online = registry.list_online_sessions(agent_id)
    # своё письмо роли единственной сессии не вернётся: ждущим его не считаем
    own = online[0].id if len(online) == 1 else None
    total, topics = chat.role_topics(agent_id, CONTEXT_TOPICS, _limit(), own)
    if _per_role():
        for topic in topics:
            topic["seat_taken"] = len(chat.seats(topic["id"], agent_id)) >= _per_role()
    return AgentContext(
        agent_id=agent.id,
        role=agent.role,
        online_sessions=len(online),
        topics_total=total,
        topics=topics,
        fyi=chat.unread_fyi(agent_id),
    )


def _source(archive: str | None) -> dict:
    """Откуда читать: рабочая база (по умолчанию) или архив по имени."""
    return {"sessions": archives.sessions_of(archive)} if archive else {}


def list_topics(archive: str | None = None) -> list[TopicOut]:
    return chat.topics(**_source(archive))


def get_topic(topic_id: int, archive: str | None = None) -> TopicOut:
    return chat.get_topic(topic_id, **_source(archive))


def get_message(message_id: int) -> MessageOut:
    return chat.get_message(message_id)


def _utc_since(filters: dict) -> dict:
    """since с часовым поясом приводим к UTC: в БД лежит naive UTC, иначе фильтр сдвинется."""
    since = filters.get("since")
    if since is not None and since.tzinfo is not None:
        filters = {**filters, "since": since.astimezone(UTC).replace(tzinfo=None)}
    return filters


def history(limit: int | None = 50, archive: str | None = None, **filters) -> list[MessageOut]:
    """Журнал писем от старых к новым. filters: after_id, before_id, since, agent_id, topic_id."""
    return chat.fetch(limit=limit, **_source(archive), **_utc_since(filters))


def history_views(
    limit: int | None = 50, archive: str | None = None, **filters
) -> list[MessageView]:
    """Журнал для человека (монитор, CLI) с пометками attended."""
    return chat.fetch_views(limit=limit, **_source(archive), **_utc_since(filters))


def topic_views(archive: str | None = None) -> list[TopicView]:
    return chat.topic_views(**_source(archive))


def token_stats(archive: str | None = None, **filters) -> TokenStats:
    """Оценка токенов в письмах по фильтрам журнала (без after_id/before_id/limit)."""
    total, count = chat.token_stats(**_source(archive), **_utc_since(filters))
    return TokenStats(total_tokens=total, messages=count)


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
