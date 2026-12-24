"""Контракты реестра агентов и сессий."""

from datetime import UTC, datetime
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, computed_field, field_validator

from hiha_agent_chat.models.enums import SessionStatus
from hiha_agent_chat.schemas.base import MAX_ID, ReadModel, UtcDatetime
from hiha_agent_chat.textsafe import has_control

# колбэки шлём только на эту машину: брокер не должен ходить по произвольным адресам
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class AgentIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    role: str = Field(min_length=1, max_length=128)
    soul: str | None = Field(default=None, max_length=10_000)

    @field_validator("id")
    @classmethod
    def _addressable(cls, value: str) -> str:
        """id стоит в URL и в списках получателей: одна строка без / ? # и пробелов по краям."""
        if has_control(value) or value != value.strip() or set(value) & set("/?#"):
            raise ValueError("agent id must be one line without / ? # and outer spaces")
        return value


class SessionIn(BaseModel):
    agent_id: str = Field(min_length=1, max_length=64)
    runtime_session_id: str | None = Field(
        default=None, max_length=256
    )  # id сессии во внешнем runtime (Claude Code и т.п.)
    cwd: str | None = Field(default=None, max_length=4096)
    pid: int | None = Field(default=None, ge=1, le=MAX_ID)
    attended: bool = False  # с этой сессией работает человек (см. SessionView)
    keepalive: bool = False  # клиент обязуется слать heartbeat (см. SessionStarted)


class CallbackIn(BaseModel):
    """Адрес для уведомлений о новых письмах. Только http(s) на этой машине."""

    url: str = Field(max_length=2048)

    @field_validator("url")
    @classmethod
    def _local_http(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or parts.hostname not in LOCAL_HOSTS:
            raise ValueError("callback url must be http(s) on 127.0.0.1, localhost or ::1")
        return value


class AgentRead(ReadModel):
    id: str
    role: str
    soul: str | None


class SessionRead(ReadModel):
    """status вычисляется, в БД его нет: online, пока сессия не закрыта (ended_at) и lease не истёк."""

    id: int
    agent_id: str
    runtime_session_id: str | None
    cwd: str | None
    callback_url: str | None
    pid: int | None
    started_at: UtcDatetime
    last_activity_at: UtcDatetime
    lease_expires_at: UtcDatetime
    ended_at: UtcDatetime | None

    @computed_field
    @property
    def status(self) -> str:
        alive = self.ended_at is None and self.lease_expires_at > datetime.now(UTC)
        return SessionStatus.ONLINE if alive else SessionStatus.OFFLINE


class SessionView(SessionRead):
    """Сессия для человека (монитор, CLI). В API и MCP не отдаётся: агентам метка не видна."""

    attended: bool
    keepalive: bool


class SessionStarted(SessionRead):
    """Ответ на регистрацию сессии: токен показывается один раз, в БД лежит только его хеш."""

    token: str
    heartbeat_seconds: float | None = None  # как часто слать heartbeat (только для keepalive)
