"""Архив прошлой версии схемы: читаем обновлённую копию, сам архив не меняется.

Копия лежит в `<папка архивов>/.cache/` и помнит, из чего сделана: ревизия схемы, размер и mtime
оригинала. Заменили архив или вышла новая миграция — копия строится заново.
"""

import os
import shutil
import sqlite3
import threading
from pathlib import Path

from hiha_agent_chat.db import migrate
from hiha_agent_chat.errors import StorageError, log

_lock = threading.Lock()  # alembic держит общее состояние: из потоков сервера по одному


def _revision(path: Path) -> str | None:
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)
    try:
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def readable(source: Path) -> Path:
    """Файл, который можно читать текущим кодом: сам архив или его обновлённая копия."""
    try:
        revision = _revision(source)
        if revision == (head := migrate.head()):
            return source
        if revision is None or not migrate.is_known(revision):
            raise StorageError(
                f"Archive {source.name} was made by an unknown (newer?) version of the schema"
            )
        stat = source.stat()
        cache = source.parent / ".cache"
        target = cache / f"{source.stem}.{head}.{stat.st_size}-{stat.st_mtime_ns}.db"
        with _lock:
            if not target.exists():
                _build(source, target)
        return target
    except StorageError:
        raise
    except Exception as exc:  # нет места, нет прав, файл повреждён
        log.exception("Cannot prepare the archive %s", source)
        raise StorageError(f"Cannot read the archive {source.name}: {exc}") from None


def _build(source: Path, target: Path) -> None:
    target.parent.mkdir(exist_ok=True)
    part = target.with_name(f"{target.name}.{os.getpid()}.part")
    try:
        shutil.copyfile(source, part)
        migrate.upgrade(db_path=part)
        part.replace(target)  # под своим именем копия появляется только целой
    finally:
        part.unlink(missing_ok=True)
    log.warning("Archive %s upgraded into %s", source.name, target.name)
    _drop_outdated(source, target)


def _drop_outdated(source: Path, keep: Path) -> None:
    """Прежние копии этого архива и копии архивов, которых больше нет."""
    for old in keep.parent.glob("*.db"):
        origin = old.name.split(".", 1)[0]
        if old != keep and (origin == source.stem or not (source.parent / f"{origin}.db").exists()):
            old.unlink(missing_ok=True)
