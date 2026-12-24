"""Общие типы параметров HTTP: id ограничены пределом SQLite, иначе вместо 422 получим 500."""

from typing import Annotated

from fastapi import Depends, Header, Path, Query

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
