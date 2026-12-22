from sqlalchemy import create_engine, event # type: ignore
from sqlalchemy.ext.asyncio import create_async_engine # type: ignore

from config import get_settings

settings = get_settings()

# Создаём директорию для SQLite
# db_path = PROJECT_ROOT 
# db_path.mkdir(parents=True, exist_ok=True)

sync_engine = create_engine(
    settings.storage.db_url,
    echo=False,
)

async_engine = create_async_engine(
    settings.storage.db_url,
    echo=False,
)

if sync_engine.dialect.name == "sqlite":
    @event.listens_for(sync_engine, "connect")
    def _fk_on(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

if async_engine.dialect.name == "sqlite":
    @event.listens_for(async_engine, "connect")
    def _fk_on(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")
