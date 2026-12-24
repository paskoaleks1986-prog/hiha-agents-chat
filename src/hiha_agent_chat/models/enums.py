from enum import StrEnum


class TopicStatus(StrEnum):
    """Статус темы дискуссии (topics.status)."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    POSTPONED = "postponed"
    RESOLVED = "resolved"
    CLOSED = "closed"


# статусы, при которых тема считается завершённой (closed_at заполняется)
TOPIC_FINAL_STATUSES = frozenset({TopicStatus.RESOLVED, TopicStatus.CLOSED})


class TopicPriority(StrEnum):
    """Приоритет темы (topics.priority): темы super раздаются сессиям раньше обычных."""

    NORMAL = "normal"
    SUPER = "super"


# в этих статусах письма темы раздаются сессиям (inbox); в остальных тема «на паузе» или завершена
TOPIC_ACTIVE_STATUSES = frozenset({TopicStatus.OPEN, TopicStatus.IN_PROGRESS})


class AttachmentKind(StrEnum):
    """Тип вложения (attachments.kind)."""

    FILE = "file"
    WEB = "web"


class SessionStatus(StrEnum):
    """Статус сессии агента: вычисляется по lease и ended_at, в БД не хранится."""

    ONLINE = "online"
    OFFLINE = "offline"
