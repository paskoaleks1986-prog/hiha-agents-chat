from sqlalchemy import create_engine, event  # type: ignore
from sqlalchemy.ext.asyncio import create_async_engine  # type: ignore

from hiha_agent_chat.config import get_settings

settings = get_settings()

# Создаём директорию для SQLite
# db_path = PROJECT_ROOT
# db_path.mkdir(parents=True, exist_ok=True)

sync_engine = create_engine(
    settings.storage.db_url,
    echo=False,
)

async_engine = create_async_engine(
    settings.storage.async_db_url,
    echo=False,
)


def _on_connect(dbapi_conn, _):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    if settings.storage.wal:
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA busy_timeout=5000")
    cur.close()


if settings.storage.backend == "sqlite":
    event.listen(sync_engine, "connect", _on_connect)
    event.listen(async_engine.sync_engine, "connect", _on_connect)
