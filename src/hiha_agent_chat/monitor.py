import time
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from hiha_agent_chat.clock import to_local, utcnow
from hiha_agent_chat.core import archive as archives
from hiha_agent_chat.core import message, registry
from hiha_agent_chat.errors import Invalid
from hiha_agent_chat.errors import log as logger
from hiha_agent_chat.schemas.base import MAX_ID
from hiha_agent_chat.storage.repositories import user

router = APIRouter()

# Ограничение перебора пароля: после MAX_FAILS неудач с одного адреса вход закрыт на LOCK_SECONDS.
# Счётчик в памяти процесса: после перезапуска сервера он обнуляется.
MAX_FAILS = 5
LOCK_SECONDS = 300
_failures: dict[str, list[float]] = {}  # адрес -> моменты неудач (monotonic)


def _locked_for(client: str) -> int:
    """Сколько секунд вход с адреса ещё закрыт (0 — открыт)."""
    now = time.monotonic()
    recent = [t for t in _failures.get(client, []) if now - t < LOCK_SECONDS]
    _failures[client] = recent
    return int(LOCK_SECONDS - (now - recent[0])) + 1 if len(recent) >= MAX_FAILS else 0


templates = Jinja2Templates(directory=Path(__file__).resolve().parent / "templates")
templates.env.filters["local"] = to_local


def _number(name: str, value: str, limit: int = MAX_ID) -> int | None:
    """Фильтр из формы: пустое значение = без фильтра, не число или слишком большое = ошибка."""
    if not value:
        return None
    # isdigit пропускает «²», а int() на нём и на тысячах цифр падает
    if not (value.isascii() and value.isdigit() and len(value) <= 19) or int(value) > limit:
        raise Invalid(f"Filter {name!r} must be a number up to {limit}")
    return int(value)


def require_user(request: Request) -> None:
    if request.session.get("user"):
        return
    if "HX-Request" in request.headers:  # сессия пропала во время опроса
        raise HTTPException(401, headers={"HX-Redirect": "/login"})
    raise HTTPException(303, headers={"Location": "/login"})


@router.get("/login")
def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html")


@router.post("/login")
def login(request: Request, username: str = Form(), password: str = Form()):
    client = request.client.host if request.client else "unknown"
    if wait := _locked_for(client):
        logger.warning("Login locked for %s: too many failed attempts", client)
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": f"Too many failed attempts, try again in {wait // 60 + 1} min"},
            status_code=429,
            headers={"Retry-After": str(wait)},
        )
    if not user.check_password(username, password):
        _failures.setdefault(client, []).append(time.monotonic())
        return templates.TemplateResponse(
            request, "login.html", {"error": "Invalid login or password"}, status_code=401
        )
    _failures.pop(client, None)
    request.session["user"] = username
    return RedirectResponse("/", status_code=303)


@router.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@router.get("/", dependencies=[Depends(require_user)])
def index(request: Request, archive: str = ""):
    return templates.TemplateResponse(
        request,
        "monitor.html",
        {
            "topics": message.topic_views(archive or None),
            "agents": registry.list_agents(),
            "archive": archive,
            "archives": archives.list_archives(),
        },
    )


@router.get("/topics", dependencies=[Depends(require_user)])
def open_topics(request: Request):
    """Фрагмент: незавершённые темы с кнопкой закрытия и заполненность базы."""
    rows = [t for t in message.topic_views() if t.status not in ("resolved", "closed")]
    rows.sort(key=lambda t: not t.attended)  # темы пользователя сверху, порядок внутри прежний
    return templates.TemplateResponse(
        request, "topics.html", {"topics": rows, "fill": archives.status()}
    )


@router.post("/topics/{topic_id}/close", dependencies=[Depends(require_user)])
def close_topic(request: Request, topic_id: int):
    """Оператор закрывает тему: она уедет в архив при следующей архивации."""
    # заголовок ставит только htmx со своей страницы: простая чужая форма так не умеет
    if "HX-Request" not in request.headers or not 0 < topic_id <= MAX_ID:
        raise HTTPException(400)
    message.close_topic(topic_id)
    return open_topics(request)


@router.get("/sessions", dependencies=[Depends(require_user)])
def sessions(request: Request):
    """Фрагмент со списком сессий: живые сверху, затем недавние закрытые."""
    rows = registry.top_sessions()
    return templates.TemplateResponse(request, "sessions.html", {"sessions": rows})


@router.get("/log", dependencies=[Depends(require_user)])
def log(request: Request, topic: str = "", agent: str = "", days: str = "", archive: str = ""):
    source = archive or None
    filters = {
        "topic_id": _number("topic", topic),
        "agent_id": agent or None,
        "since": utcnow() - timedelta(days=n) if (n := _number("days", days, 3650)) else None,
    }
    messages = message.history_views(200, source, **filters)
    return templates.TemplateResponse(
        request,
        "log.html",
        {
            "rows": message.as_tree(messages, newest_first=True),
            "topics": {t.id: t for t in message.topic_views(source)},
            "shown": message.token_stats(
                source, **filters
            ),  # по фильтру, а не только последние 200
            "total": message.token_stats(source),
        },
    )
