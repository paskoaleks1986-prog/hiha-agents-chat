"""Тела запросов API для писем и тем."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from hiha_agent_chat.models import TopicPriority, TopicStatus
from hiha_agent_chat.schemas.base import MAX_ID, UtcDatetime
from hiha_agent_chat.schemas.cli import MessageOut


class TopicIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    priority: TopicPriority = TopicPriority.NORMAL


class TopicPatch(BaseModel):
    """Меняется то, что передано; нужно хотя бы одно поле. Менять может только роль-автор."""

    status: TopicStatus | None = None
    priority: TopicPriority | None = None

    @model_validator(mode="after")
    def _something_to_change(self):
        if self.status is None and self.priority is None:
            raise ValueError("status or priority is required")
        return self


# путь или URL: вложения целиком уходят в контекст получателя, мимо лимита на текст
Target = Annotated[str, Field(min_length=1, max_length=4096)]


class MessageIn(BaseModel):
    to: list[str] = Field(default_factory=list, max_length=50)  # роли: письмо берёт любая сессия
    to_sessions: list[Annotated[int, Field(ge=1, le=MAX_ID)]] = Field(
        default_factory=list, max_length=50
    )  # «дать задачу»: письмо сразу закреплено за этими сессиями
    listeners: list[str] = Field(default_factory=list, max_length=50)  # роли, ответ не нужен
    text_msg: str = Field(min_length=1, max_length=100_000)
    topic_id: int | None = Field(
        default=None, ge=1, le=MAX_ID
    )  # нужен новой цепочке; ответу хватает reply_to
    reply_to: int | None = Field(default=None, ge=1, le=MAX_ID)
    files: list[Target] = Field(default_factory=list, max_length=50)
    links: list[Target] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _has_recipient(self):
        if not self.to and not self.to_sessions and not self.listeners:
            raise ValueError("to, to_sessions or listeners is required")
        return self


class TokenStats(BaseModel):
    """Оценка токенов (tokens.estimate_tokens), не точный счёт модели."""

    total_tokens: int
    messages: int


class DeliveryOut(BaseModel):
    """Кто сможет прочитать письмо сейчас: ответ отправителю на отправку."""

    agent_id: str
    online_sessions: int
    warning: str | None = None


class SentOut(MessageOut):
    delivery: list[DeliveryOut]
    duplicate: bool = False  # повтор запроса: письмо уже было, копия не создана


class DroppedOut(BaseModel):
    """Вопрос, который закрытие темы сняло до того, как адресат его взял."""

    message_id: int
    agent_id: str


class ClosedOut(MessageOut):
    """Письмо-итог и то, что закрытие сняло непрочитанным: автор решает, повторять ли."""

    dropped: list[DroppedOut] = []


class RecipientIn(BaseModel):
    agent_id: str = Field(min_length=1, max_length=64)
    listener: bool = False


class CloseIn(BaseModel):
    """Итог, которым автор закрывает тему."""

    text_msg: str = Field(min_length=1, max_length=100_000)
    status: Literal["resolved", "closed"] = "resolved"


class PendingOut(BaseModel):
    topic_id: int
    count: int
    last_message_id: int  # самое новое из ждущих: при том же count отличает новое письмо
    full: bool = False  # тема набрала лимит: новых ответов не будет, её пора закрывать


class ContextTopic(BaseModel):
    """Активная тема роли в стартовом контексте: только счётчики, текстов писем нет."""

    id: int
    title: str
    status: str
    priority: str
    opened_by: str
    messages: int
    last_message_id: int | None = None
    last_message_at: UtcDatetime | None = None
    last_sender_id: str | None = None
    waiting: int  # письма темы, где от роли ждут ответ и их ещё никто не взял
    # тему уже ведут живые сессии роли, новой места нет (topic_sessions_per_role)
    seat_taken: bool = False


class ContextFyi(BaseModel):
    """Невзятые письма «к сведению» в теме (тема может быть уже закрыта)."""

    topic_id: int
    count: int


class AgentContext(BaseModel):
    """Что роль ведёт сейчас: для сессии, которая только что стартовала или потеряла контекст."""

    agent_id: str
    role: str
    online_sessions: int
    topics_total: int  # активных тем у роли всего; в `topics` — не больше предела
    topics: list[ContextTopic]
    fyi: list[ContextFyi] = []


class ArchiveOut(BaseModel):
    name: str
    size: int  # байт
