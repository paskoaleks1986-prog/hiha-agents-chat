"""Время: в БД хранится UTC без tzinfo, наружу (API) отдаётся с UTC, человеку показывается локальным."""

from datetime import UTC, datetime


def utcnow() -> datetime:
    """Текущее UTC для записи в БД (naive: SQLite не хранит часовой пояс)."""
    return datetime.now(UTC).replace(tzinfo=None)


def as_utc(dt: datetime) -> datetime:
    """Время из БД (naive UTC) -> aware UTC."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def to_local(dt: datetime) -> datetime:
    """Для вывода человеку (CLI, монитор)."""
    return as_utc(dt).astimezone()
