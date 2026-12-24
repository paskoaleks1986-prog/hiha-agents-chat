"""Ошибки сервиса. Один набор для всех транспортов (HTTP, CLI, монитор).

Группы (по тому, что с ними делает транспорт):
  Invalid (422)       запрос неверен по смыслу, схема этого не поймала
  Unauthorized (401)  нет токена сессии или он неверен
  NotFound (404)      нет агента, сессии, темы, письма
  Forbidden (403)     действие запрещено правилом (закрывает тему только её автор)
  Conflict (409)      состояние не позволяет: сессия offline, тема закрыта, конфликт данных
  StorageError (503)  БД недоступна или не создана
  InternalError (500) непредвиденное; подробности только в логе, наружу общий текст

Тексты сообщений английские, они уходят клиенту. Подробности (SQL, трейс) только в лог.
Лог: warning — продолжаем работать (потеряли гонку, нарушение ограничения БД),
error — операция не выполнена по вине инфраструктуры.
"""

import logging

from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError

log = logging.getLogger("hiha_agent_chat")


class ChatError(Exception):
    status = 400  # HTTP-статус для API
    code = "error"  # машинное имя ошибки для клиентов


class Invalid(ChatError):
    status = 422
    code = "invalid"


class NotFound(ChatError):
    status = 404
    code = "not_found"


class Unauthorized(ChatError):
    """Нет токена сессии или он неверен (про существование сессии не сообщаем)."""

    status = 401
    code = "unauthorized"


class Forbidden(ChatError):
    status = 403
    code = "forbidden"


class Conflict(ChatError):
    status = 409
    code = "conflict"


class SessionExpired(Conflict):
    """Сессия закрыта или её lease истёк: клиенту нужно зарегистрировать новую."""

    code = "session_expired"


class TopicClosed(Conflict):
    code = "topic_closed"


class TopicLimit(Conflict):
    """Тема набрала лимит писем: писать может только открывшая её роль."""

    code = "topic_limit"


class TopicSeat(Conflict):
    """В теме уже работает другая сессия этой роли (topic_sessions_per_role)."""

    code = "topic_seat"


class StorageError(ChatError):
    status = 503
    code = "storage_unavailable"


class InternalError(ChatError):
    status = 500
    code = "internal"


def to_chat_error(exc: Exception) -> ChatError | None:
    """Ошибка БД -> ChatError (с записью в лог). ChatError возвращается как есть, прочее — None."""
    if isinstance(exc, ChatError):
        return exc
    if isinstance(exc, IntegrityError):
        log.warning("Constraint violated: %s", exc.orig)
        return Conflict("Request conflicts with stored data")
    if isinstance(exc, SQLAlchemyError):
        detail = str(getattr(exc, "orig", exc))
        if isinstance(exc, OperationalError) and "no such table" in detail:
            message = "Database is not initialised; run `hiha db create`"
        elif isinstance(exc, OperationalError) and ("locked" in detail or "busy" in detail):
            message = "Database is busy, try again"
        else:
            message = "Database is unavailable"
        log.error("Database error: %s", detail, exc_info=exc)
        return StorageError(message)
    return None
