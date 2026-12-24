"""Перевод ошибок в HTTP-ответы для всего приложения.

/api/*      -> JSON {"detail": "...", "code": "..."} и статус из ChatError
HTMX-опрос  -> фрагмент <p class="err"> со статусом 200 (htmx не показывает ответы с ошибкой)
остальное   -> короткая HTML-страница со статусом ошибки
"""

from html import escape

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from hiha_agent_chat.errors import ChatError, InternalError, log, to_chat_error


def _reply(request: Request, err: ChatError):
    if request.url.path.startswith("/api/"):
        headers = {"WWW-Authenticate": "Bearer"} if err.status == 401 else None
        return JSONResponse(
            {"detail": str(err), "code": err.code}, status_code=err.status, headers=headers
        )
    html = f'<p class="err">Error: {escape(str(err))}</p>'
    if "HX-Request" in request.headers:
        return HTMLResponse(html)
    return HTMLResponse(html, status_code=err.status)


def install(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError):
        # присланные значения не повторяем: непечатаемый символ в них ронял сам ответ (500)
        detail = [{k: e[k] for k in ("type", "loc", "msg") if k in e} for e in exc.errors()]
        return JSONResponse({"detail": detail}, status_code=422)

    @app.exception_handler(ChatError)
    @app.exception_handler(SQLAlchemyError)
    async def _known(request: Request, exc: Exception):
        return _reply(request, to_chat_error(exc))

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        # подробности только в лог, клиенту общий текст
        log.error("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
        return _reply(request, InternalError("Internal error"))
