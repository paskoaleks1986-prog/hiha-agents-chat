from alembic import context
from sqlalchemy import create_engine

from hiha_agent_chat.config import get_settings
from hiha_agent_chat.models import Base   # импорт models регистрирует ВСЕ таблицы

target_metadata = Base.metadata
URL = get_settings().storage.db_url

OPTS = dict(
    target_metadata=target_metadata,
    render_as_batch=True,   # SQLite не умеет ALTER для ограничений: Alembic пересоберёт таблицу
    compare_type=True,      # замечать смену типа колонки
)


def run_migrations_offline() -> None:
    context.configure(url=URL, literal_binds=True, **OPTS)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # SQLite создаёт файл, но не каталог: нужно и для upgrade, и для revision
    get_settings().storage.resolved_path.parent.mkdir(parents=True, exist_ok=True)
    # свой движок, БЕЗ нашего PRAGMA-хука: при FK=ON пересборка таблиц в batch-режиме падает
    engine = create_engine(URL)
    with engine.connect() as conn:
        context.configure(connection=conn, **OPTS)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()