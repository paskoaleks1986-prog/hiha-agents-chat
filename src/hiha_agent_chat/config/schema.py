import secrets
from pathlib import Path
from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]   # было parents[2] → src/, а нужен корень репо


class ServerSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)


class StorageSettings(BaseModel):
    backend: str = "sqlite"
    path: Path = PROJECT_ROOT / "db_hiha.db"
    wal: bool = True

    @property
    def resolved_path(self) -> Path:
        p = self.path.expanduser()
        return p if p.is_absolute() else PROJECT_ROOT / p

    @property
    def db_url(self) -> str:
        return f"{self.backend}:///{self.resolved_path}"

    @property
    def async_db_url(self) -> str:
        return f"{self.backend}+aiosqlite:///{self.resolved_path}"


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="HIHA_",
        env_nested_delimiter="__",
        env_file=PROJECT_ROOT / ".env",
        extra="ignore",
    )
    server: ServerSettings = Field(default_factory=ServerSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    secret_key: SecretStr = Field(default_factory=lambda: SecretStr(secrets.token_hex(32)))
