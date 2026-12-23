"""Контракты реестра агентов и сессий."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, computed_field

from hiha_agent_chat.models.enums import SessionStatus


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
    id: int
    agent_id: str
    runtime_session_id: str | None
    pid: int | None
    status: str
    started_at: datetime
    last_activity_at: datetime
    lease_expires_at: datetime
    ended_at: datetime | None

    @computed_field
    @property
    def online(self) -> bool:
        """Online = статус online и lease ещё не истёк (на момент чтения)."""
        return self.status == SessionStatus.ONLINE and self.lease_expires_at > datetime.now()
