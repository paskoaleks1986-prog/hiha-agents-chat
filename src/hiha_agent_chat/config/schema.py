from pathlib import Path

from pydantic import BaseModel, Field # type: ignore

PROJECT_ROOT = Path(__file__).resolve().parents[2]

class ServerSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)


class StorageSetting(BaseModel):
    backend: str = "sqlite"
    path: str = f"{PROJECT_ROOT}/db_hiha.db"
    wal: bool = True

    @property
    def db_url(self):
        return f"{self.backend}///{self.path}" 

    @property
    def async_db_url(self):
        return f"{self.backend}+aiosqlite///{self.path}"


class AppSettings(BaseModel):
    server: ServerSettings = Field(default_factory=ServerSettings)
    storage: StorageSetting = Field(default_factory=StorageSetting)
