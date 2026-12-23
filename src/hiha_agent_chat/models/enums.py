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


class AttachmentKind(StrEnum):
    """Тип вложения (attachments.kind)."""

    FILE = "file"
    WEB = "web"


class SessionStatus(StrEnum):
    """Статус сессии агента (agent_sessions.status)."""

    ONLINE = "online"
    OFFLINE = "offline"
