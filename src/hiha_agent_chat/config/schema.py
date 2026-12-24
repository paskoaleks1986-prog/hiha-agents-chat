import secrets
from pathlib import Path

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_HOME = Path.home() / ".hiha-agent-chat"


class ServerSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    # токен сессии для действий от её имени; False только для отладки на своей машине
    require_token: bool = True


class StorageSettings(BaseModel):
    backend: str = "sqlite"
    path: Path = DEFAULT_HOME / "db_hiha.db"
    wal: bool = True
    # куда складывать архивы; пусто — папка archive рядом с базой
    archive_dir: Path | None = None
    # порог писем: при старте сервера, достигнув его, завершённые темы уезжают в архив. 0 — никогда
    archive_after_messages: int = Field(default=10_000, ge=0)

    @property
    def resolved_path(self) -> Path:
        return self.path.expanduser().resolve()

    @property
    def resolved_archive_dir(self) -> Path:
        if self.archive_dir is None:
            return self.resolved_path.parent / "archive"
        return self.archive_dir.expanduser().resolve()

    @property
    def db_url(self) -> str:
        return f"{self.backend}:///{self.resolved_path}"

    @property
    def async_db_url(self) -> str:
        return f"{self.backend}+aiosqlite:///{self.resolved_path}"


class RegistrySettings(BaseModel):
    # Claude Code молчит минутами, поэтому lease не секундный. Обычной сессии (CLI, HTTP) отдельный
    # heartbeat не нужен: активность подтверждают сами действия (send, inbox, pending, вход в wait…)
    session_lease_seconds: int = Field(default=600, gt=0)
    # срок сессии с keepalive (MCP): процесс подтверждает жизнь каждую треть срока. Убитая сессия
    # освобождает письма и место в теме через это время, а не через claim_hold_seconds
    keepalive_lease_seconds: int = Field(default=90, ge=3)
    # максимум, сколько письмо держит сессия: пока оно у сессии, её lease не короче этого срока,
    # а по его истечении письмо может перехватить другая сессия роли
    claim_hold_seconds: int = Field(default=3600, gt=0)
    # защита от зацикливания: столько писем в теме, дальше пишет только открывшая её роль,
    # и письма темы получает только она. 0 — без лимита
    topic_message_limit: int = Field(default=20, ge=0)
    # сколько сессий одной роли работают в одной теме (пишут в неё и получают её письма): у роли
    # в обсуждении один голос. Оркестратор поднимает при необходимости, 0 — без ограничения
    topic_sessions_per_role: int = Field(default=1, ge=0)
    callback_retries: int = Field(
        default=3, ge=0
    )  # повторов колбэка после сбоя, затем он снимается
    callback_retry_seconds: int = Field(
        default=10, gt=0
    )  # пауза перед 1-м повтором, дальше вдвое больше
    callback_delay_seconds: int = Field(
        default=5, ge=0
    )  # пауза перед уведомлением по callback, письма за неё склеиваются

    @model_validator(mode="after")
    def _hold_not_shorter_than_lease(self):
        if self.claim_hold_seconds < self.session_lease_seconds:
            raise ValueError("claim_hold_seconds must not be less than session_lease_seconds")
        return self


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="HIHA_",
        env_nested_delimiter="__",
        env_file=".env",
        extra="ignore",
    )
    server: ServerSettings = Field(default_factory=ServerSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    registry: RegistrySettings = Field(default_factory=RegistrySettings)
    secret_key: SecretStr = Field(default_factory=lambda: SecretStr(secrets.token_hex(32)))
