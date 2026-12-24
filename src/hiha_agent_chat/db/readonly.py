"""Подключение к файлу архива только на чтение. Рабочие движки (engine.py) не затрагиваются."""

import sqlite3
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool


def readonly_sessions(path: Path) -> sessionmaker:
    """Фабрика сессий для одного файла. immutable: архив после создания не меняется."""
    uri = f"{path.as_uri()}?mode=ro&immutable=1"
    engine = create_engine(
        "sqlite://",
        creator=lambda: sqlite3.connect(uri, uri=True, check_same_thread=False),
        poolclass=NullPool,  # соединения не копятся: файлов может быть много
    )
    return sessionmaker(bind=engine, expire_on_commit=False)
