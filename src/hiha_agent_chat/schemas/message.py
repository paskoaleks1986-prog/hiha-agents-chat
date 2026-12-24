"""Тела запросов API для писем и тем."""

from typing import Annotated

from pydantic import BaseModel, Field, model_validator

from hiha_agent_chat.models import TopicPriority, TopicStatus
from hiha_agent_chat.schemas.base import MAX_ID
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


class MessageIn(BaseModel):
    to: list[str] = Field(default_factory=list, max_length=50)  # роли: письмо берёт любая сессия
    to_sessions: list[Annotated[int, Field(ge=1, le=MAX_ID)]] = Field(
        default_factory=list, max_length=50
    )  # «дать задачу»: письмо сразу закреплено за этими сессиями
    text_msg: str = Field(min_length=1, max_length=100_000)
    topic_id: int | None = Field(
        default=None, ge=1, le=MAX_ID
    )  # нужен новой цепочке; ответу хватает reply_to
    reply_to: int | None = Field(default=None, ge=1, le=MAX_ID)
    files: list[str] = Field(default_factory=list, max_length=50)
    links: list[str] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _has_recipient(self):
        if not self.to and not self.to_sessions:
            raise ValueError("to or to_sessions is required")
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


class PendingOut(BaseModel):
    topic_id: int
    count: int


class ArchiveOut(BaseModel):
    name: str
    size: int  # байт
