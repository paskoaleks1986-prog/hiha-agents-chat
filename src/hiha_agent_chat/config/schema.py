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

    @property
    def resolved_path(self) -> Path:
        return self.path.expanduser().resolve()

    @property
    def db_url(self) -> str:
        return f"{self.backend}:///{self.resolved_path}"

    @property
    def async_db_url(self) -> str:
        return f"{self.backend}+aiosqlite:///{self.resolved_path}"


class RegistrySettings(BaseModel):
    # Claude Code молчит минутами, поэтому lease не секундный
    heartbeat_interval_seconds: int = Field(default=60, gt=0)
    session_lease_seconds: int = Field(default=600, gt=0)  # продлевается любым вызовом сессии
    # максимум, сколько письмо держит сессия: пока оно у сессии, её lease не короче этого срока,
    # а по его истечении письмо может перехватить другая сессия роли
    claim_hold_seconds: int = Field(default=3600, gt=0)
    expire_check_seconds: int = Field(
        default=15, gt=0
    )  # как часто фон закрывает просроченные сессии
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
    def _lease_longer_than_heartbeat(self):
        if self.session_lease_seconds <= self.heartbeat_interval_seconds:
            raise ValueError(
                "session_lease_seconds must be greater than heartbeat_interval_seconds"
            )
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
