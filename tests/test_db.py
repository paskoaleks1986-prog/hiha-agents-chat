import pytest
from sqlalchemy import inspect, text

from hiha_agent_chat.config import get_settings
from hiha_agent_chat.db import sync_engine
from hiha_agent_chat.db.init import drop_db, init_db

EXPECTED_TABLES = {
    "agents",
    "agent_sessions",
    "topics",
    "messages",
    "recipients",
    "attachments",
    "users",
}


@pytest.fixture(autouse=True)
def clean_db():
    drop_db()
    yield
    drop_db()


def test_init_db_creates_tables_with_pragmas() -> None:
    path = get_settings().storage.resolved_path
    assert not path.exists()

    init_db()  # заодно создаёт отсутствующий каталог

    assert path.exists()
    assert EXPECTED_TABLES <= set(inspect(sync_engine).get_table_names())
    with sync_engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"


def test_drop_db_removes_files_and_is_idempotent() -> None:
    path = get_settings().storage.resolved_path
    assert drop_db() is False  # файла нет

    init_db()
    with sync_engine.begin() as conn:  # запись создаёт -wal
        conn.execute(text("INSERT INTO agents (id, role, cwd) VALUES ('a', 'r', '.')"))

    assert drop_db() is True
    assert not path.exists()
    assert not path.with_name(path.name + "-wal").exists()
    assert not path.with_name(path.name + "-shm").exists()
    assert drop_db() is False


def test_migrations_match_models() -> None:
    from hiha_agent_chat.db import migrate

    init_db()
    migrate.check()  # упадёт, если в моделях есть изменения без миграции
