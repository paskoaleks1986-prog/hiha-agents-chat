from sqlalchemy import create_engine, event

from hiha_agent_chat.config import get_settings

settings = get_settings()

sync_engine = create_engine(
    settings.storage.db_url,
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
