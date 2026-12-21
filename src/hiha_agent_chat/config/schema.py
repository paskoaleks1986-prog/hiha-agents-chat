from pydantic import BaseModel, Field # type: ignore


class ServerSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)


class AppSettings(BaseModel):
    server: ServerSettings = Field(default_factory=ServerSettings)
