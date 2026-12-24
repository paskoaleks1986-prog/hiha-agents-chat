"""Архивация: завершённые темы (resolved, closed) уезжают из рабочей базы в отдельный файл.

Архив — полная копия базы на момент архивации, один файл. Рабочая база остаётся на месте: из неё
удаляются скопированные завершённые темы. Открытые темы, агенты, пользователи и живые сессии
никуда не деваются.
"""

import re
import time
from dataclasses import dataclass
from pathlib import Path

from hiha_agent_chat.clock import utcnow
from hiha_agent_chat.config import get_settings
from hiha_agent_chat.db import archive_compat
from hiha_agent_chat.db.readonly import readonly_sessions
from hiha_agent_chat.errors import NotFound, StorageError, log
from hiha_agent_chat.storage.repositories import archive as repo


@dataclass
class Status:
    messages: int
    finished_messages: int
    finished_topics: int
    limit: int  # 0 — порога нет

    @property
    def percent(self) -> int | None:
        return round(100 * self.messages / self.limit) if self.limit else None

    @property
    def crowded(self) -> bool:
        """Даже после архивации останется больше половины порога: пора закрывать темы."""
        return bool(self.limit) and (self.messages - self.finished_messages) * 2 >= self.limit


@dataclass
class Result:
    path: Path
    removed: list[tuple[int, str]]  # (id, название) тем, ушедших из рабочей базы
    messages: int
    sessions: int
    compacted: bool

    @property
    def topics(self) -> int:
        return len(self.removed)


def status() -> Status:
    total, finished, topics = repo.counts()
    return Status(total, finished, topics, get_settings().storage.archive_after_messages)


def finished_topics(limit: int = 20) -> list[tuple[int, str, str]]:
    return repo.finished_topics(limit)


@dataclass
class Archive:
    name: str
    size: int  # байт


def list_archives() -> list[Archive]:
    """Архивы текущей базы, свежие сверху. Папка общая с соседними базами, поэтому по имени."""
    storage = get_settings().storage
    folder = storage.resolved_archive_dir
    if not folder.is_dir():
        return []
    own = re.compile(rf"{re.escape(storage.resolved_path.stem)}-\d{{8}}-\d{{6}}(-\d+)?\.db")
    found = (f for f in folder.glob("*.db") if own.fullmatch(f.name))
    files = sorted(found, key=lambda f: (f.stat().st_mtime, f.name), reverse=True)
    return [Archive(f.name, f.stat().st_size) for f in files]


def sessions_of(name: str):
    """Фабрика сессий архива по имени из списка (путь снаружи не принимаем)."""
    wanted = name if name.endswith(".db") else f"{name}.db"
    if wanted not in {a.name for a in list_archives()}:
        raise NotFound(f"Archive {name!r} not found")
    path = get_settings().storage.resolved_archive_dir / wanted
    return readonly_sessions(archive_compat.readable(path))


STALE_SECONDS = 3600  # недописанная копия старше этого — остаток убитого процесса


def _drop_stale(folder: Path, stem: str) -> None:
    for part in folder.glob(f"{stem}-*.db.part*"):
        try:  # свежий файл может прямо сейчас писать другой процесс
            if time.time() - part.stat().st_mtime > STALE_SECONDS:
                part.unlink()
        except OSError as exc:
            log.warning("Cannot remove the unfinished copy %s: %s", part, exc)


def _target() -> Path:
    storage = get_settings().storage
    folder = storage.resolved_archive_dir
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log.error("Cannot create the archive folder %s: %s", folder, exc)
        raise StorageError(f"Cannot create the archive folder {folder}") from None
    _drop_stale(folder, storage.resolved_path.stem)
    stem = f"{storage.resolved_path.stem}-{utcnow():%Y%m%d-%H%M%S}"
    target, n = folder / f"{stem}.db", 1
    while target.exists():
        target, n = folder / f"{stem}-{n}.db", n + 1
    return target


def run() -> Result | None:
    """Архивирует завершённые темы. None — архивировать нечего."""
    ids, last_message, last_session = repo.marks()
    if not ids:
        return None
    total = repo.counts()[0]
    target = _target()
    repo.snapshot(target, total)
    removed, messages, sessions = repo.purge(ids, last_message, last_session, utcnow())
    log.warning("Archived %d topics, %d messages to %s", len(removed), messages, target)
    return Result(target, removed, messages, sessions, repo.compact())


def run_if_full() -> Result | None:
    """Вызывается при старте сервера: архивирует, только если порог достигнут."""
    state = status()
    if not state.limit or state.messages < state.limit:
        return None
    result = run()
    if state.crowded:
        log.warning(
            "Open topics still hold %d of %d messages: close the ones that are no longer needed",
            state.messages - state.finished_messages,
            state.limit,
        )
    return result
