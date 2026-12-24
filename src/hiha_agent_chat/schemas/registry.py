"""Контракты реестра агентов и сессий."""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, computed_field, field_validator

from hiha_agent_chat.clock import as_utc
from hiha_agent_chat.models.enums import SessionStatus

# в БД лежит naive UTC; в ответах API время всегда с tzinfo=UTC
UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]


class AgentIn(BaseModel):
    id: str
    role: str
    soul: str | None = None
    cwd: str


class SessionIn(BaseModel):
    agent_id: str
    runtime_session_id: str | None = None  # id сессии во внешнем runtime (Claude Code и т.п.)
    pid: int | None = None


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)


class AgentRead(_Out):
    id: str
    role: str
    soul: str | None
    cwd: str


class SessionRead(_Out):
    """status — эффективный: online только если lease не истёк (в БД до expire_sessions
    может лежать online). online — то же самое булевым флагом."""

    id: int
    agent_id: str
    runtime_session_id: str | None
    pid: int | None
    started_at: UtcDatetime
    last_activity_at: UtcDatetime
    lease_expires_at: UtcDatetime
    ended_at: UtcDatetime | None
    status: str  # последним: валидатору нужен lease_expires_at

    @field_validator("status")
    @classmethod
    def _effective_status(cls, value: str, info) -> str:
        lease = info.data.get("lease_expires_at")
        if value == SessionStatus.ONLINE and lease is not None and lease <= datetime.now(UTC):
            return SessionStatus.OFFLINE
        return value

    @computed_field
    @property
    def online(self) -> bool:
        return self.status == SessionStatus.ONLINE
