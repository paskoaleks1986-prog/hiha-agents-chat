"""Письма и темы от имени сессии: политика поверх репозитория чата.

Что здесь: любой вызов живой сессии продлевает её lease (отдельный heartbeat не нужен),
сессия, которая держит письмо, живёт до claim_hold_seconds, роль для темы берётся из сессии.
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
from hiha_agent_chat.schemas.message import DeliveryOut, TokenStats
from hiha_agent_chat.storage.repositories import chat


def _hold() -> timedelta:
    return timedelta(seconds=get_settings().registry.claim_hold_seconds)


def _limit() -> int:
    return get_settings().registry.topic_message_limit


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


def close_topic(topic_id: int) -> None:
    """Оператор закрывает любую тему (забытую, зациклившуюся). Агенты — только через статус."""
    chat.close_topic(topic_id)


def send(session_id: int, to: list[str], text_msg: str, **kwargs) -> int:
    """Письмо от сессии. kwargs: topic_id, reply_to, files, links, to_sessions."""
    registry.heartbeat(session_id)  # закрытая или просроченная сессия получит SessionExpired
    message_id = chat.send(session_id, to, text_msg, limit=_limit(), **kwargs)
    notify.notify_new_mail(to, kwargs.get("to_sessions", []))
    return message_id


def delivery_status(message_id: int) -> list[DeliveryOut]:
    """Кто прочитает письмо сейчас. Нет живых сессий — письмо ждёт, но отправитель об этом знает."""
    result = []
    msg = chat.get_message(message_id)
    limit = _limit()
    if limit and chat.token_stats(topic_id=msg.topic_id)[1] >= limit:
        warning = (
            f"Topic {msg.topic_id} reached the limit of {limit} messages: nothing from it is "
            "delivered any more; the agent that opened it must conclude it"
        )
        return [
            DeliveryOut(agent_id=r.agent_id, online_sessions=0, warning=warning)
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
        online = len(registry.list_online_sessions(rec.agent_id))
        warning = None if online else f"No active sessions of {rec.agent_id!r}: the message waits"
        result.append(DeliveryOut(agent_id=rec.agent_id, online_sessions=online, warning=warning))
    return result


def remove_recipient(session_id: int, message_id: int, role: str) -> MessageOut:
    """Отправитель убирает получателя, пока тот не взял письмо (например, некому читать)."""
    sender = registry.heartbeat(session_id).agent_id
    chat.remove_recipient(message_id, role, by=sender)
    return chat.get_message(message_id)


def wait_ready(session_id: int, touch: bool = True) -> dict[int, int] | None:
    """Есть ли что-то для сессии, которая свободна. Занятая сессия ничего не ждёт (None).

    touch=True продлевает lease. Long-poll делает это один раз при входе в ожидание, повторные
    проверки в цикле (touch=False) только читают: запись на каждом проходе не нужна.
    """
    if touch:
        registry.heartbeat(session_id)
    if chat.holds_claim(session_id, _hold(), _limit()):
        return None
    return chat.pending(session_id, hold=_hold(), limit=_limit()) or None


def inbox(session_id: int, topic_id: int | None = None) -> MessageOut | None:
    """Следующее письмо сессии (FIFO). Пока она его держит, lease не короче claim_hold_seconds."""
    registry.heartbeat(session_id)
    msg = chat.inbox(session_id, topic_id, hold=_hold(), limit=_limit())
    if msg is not None:
        registry.heartbeat(session_id, holding=True)
    return msg


def pending(session_id: int) -> dict[int, int]:
    """Сколько писем ждёт сессию по темам. Ничего не закрепляет."""
    registry.heartbeat(session_id)
    return chat.pending(session_id, hold=_hold(), limit=_limit())


# --- чтение без сессии (журнал, список тем) ---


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
