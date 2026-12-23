from pathlib import Path

from sqlalchemy import inspect, text

from hiha_agent_chat.config import get_settings
from hiha_agent_chat.db import async_engine, sync_engine
from hiha_agent_chat.db.migrate import upgrade
from hiha_agent_chat.models import Base

EXPECTED_TABLES = set(Base.metadata.tables)  # берём из моделей, список не дублируем


def drop_db() -> bool:
    """Удалить файл SQLite вместе с WAL-файлами. True — удалили, False — файла не было."""
    settings = get_settings()
    if settings.storage.backend != "sqlite":
        raise RuntimeError("drop_db поддерживает только sqlite")

    path = settings.storage.resolved_path
    if not path.exists():
        return False

    # закрыть пул соединений, иначе файл останется открытым
    sync_engine.dispose()
    async_engine.sync_engine.dispose()

    # в WAL-режиме рядом лежат -wal и -shm, без них удаление неполное
    for suffix in ("", "-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
    return True


def check_db() -> dict:
    """Состояние БД без побочных эффектов (файл не создаёт)."""
    settings = get_settings()
    path = settings.storage.resolved_path
    info = {"path": str(path), "exists": path.exists(), "missing_tables": [], "foreign_keys": None}
    if not info["exists"]:
        info["missing_tables"] = sorted(EXPECTED_TABLES)
        return info
    with sync_engine.connect() as conn:
        existing = set(inspect(conn).get_table_names())
        info["missing_tables"] = sorted(EXPECTED_TABLES - existing)
        info["foreign_keys"] = bool(conn.execute(text("PRAGMA foreign_keys")).scalar())
    return info


def init_db() -> None:
    settings = get_settings()
    if settings.storage.backend == "sqlite":
        settings.storage.resolved_path.parent.mkdir(parents=True, exist_ok=True)
    upgrade()
