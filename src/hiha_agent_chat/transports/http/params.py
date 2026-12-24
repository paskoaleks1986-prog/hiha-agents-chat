"""Общие типы параметров HTTP: id ограничены пределом SQLite, иначе вместо 422 получим 500."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Header, Path, Query
from pydantic import AfterValidator

from hiha_agent_chat.config import get_settings
from hiha_agent_chat.core import registry
from hiha_agent_chat.schemas.base import MAX_ID

Id = Annotated[int, Path(ge=1, le=MAX_ID)]
OptId = Annotated[int | None, Query(ge=1, le=MAX_ID)]


def session_auth(session_id: Id, authorization: Annotated[str | None, Header()] = None) -> None:
    """Действия от имени сессии требуют её токен: `Authorization: Bearer <token>`.

    Чтение (списки, журнал, темы) токена не требует.
    """
    if not get_settings().server.require_token:
        return
    scheme, _, token = (authorization or "").partition(" ")
    registry.authenticate(session_id, token.strip() if scheme.lower() == "bearer" else None)


Authed = Depends(session_auth)


def _in_calendar(value: datetime) -> datetime:
    """Дата на краю календаря с поясом не переводится в UTC: без проверки это 500."""
    try:
        return value.astimezone(UTC) if value.tzinfo else value
    except OverflowError:
        raise ValueError("date is out of range") from None


Since = Annotated[datetime | None, AfterValidator(lambda v: _in_calendar(v) if v else v)]
