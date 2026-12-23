from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from hiha_agent_chat.clock import to_local, utcnow
from hiha_agent_chat.storage.repositories import agent_and_session, chat, user

router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).resolve().parent / "templates")
templates.env.filters["local"] = to_local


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
    if not user.check_password(username, password):
        return templates.TemplateResponse(
            request, "login.html", {"error": "Неверный логин или пароль"}, status_code=401
        )
    request.session["user"] = username
    return RedirectResponse("/", status_code=303)


@router.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@router.get("/", dependencies=[Depends(require_user)])
def index(request: Request):
    return templates.TemplateResponse(
        request, "monitor.html", {"topics": chat.topics(), "agents": agent_and_session.agents()}
    )


@router.get("/log", dependencies=[Depends(require_user)])
def log(request: Request, topic: str = "", agent: str = "", days: str = ""):
    messages = chat.fetch(
        limit=200,
        topic_id=int(topic) if topic else None,
        agent_id=agent or None,
        since=utcnow() - timedelta(days=int(days)) if days else None,
    )
    return templates.TemplateResponse(
        request,
        "log.html",
        {
            "rows": chat.as_tree(messages, newest_first=True),
            "titles": {t.id: t.title for t in chat.topics()},
        },
    )
