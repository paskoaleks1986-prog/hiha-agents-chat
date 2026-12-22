import getpass
import os
import secrets
from datetime import datetime, timedelta

from fastapi import Depends, FastAPI, Form, HTTPException, Request, APIRouter
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates


import query

router = APIRouter()
templates = Jinja2Templates(directory="templates")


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
    if not query.check_password(username, password):
        return templates.TemplateResponse(
            request, "login.html", {"error": "Неверный логин или пароль"},
            status_code=401)
    request.session["user"] = username
    return RedirectResponse("/", status_code=303)


@router.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@router.get("/", dependencies=[Depends(require_user)])
def index(request: Request):
    return templates.TemplateResponse(
        request, "monitor.html",
        {"topics": query.topics(), "agents": query.agents()})


@router.get("/log", dependencies=[Depends(require_user)])
def log(request: Request, topic: str = "", agent: str = "", days: str = ""):
    messages = query.fetch(
        limit=200,
        topic_id=int(topic) if topic else None,
        agent_id=agent or None,
        since=datetime.now() - timedelta(days=int(days)) if days else None,
    )
    return templates.TemplateResponse(request, "log.html", {
        "rows": query.as_tree(messages, newest_first=True),
        "titles": {t.id: t.title for t in query.topics()},
    })


if __name__ == "__main__":  # python monitor.py: завести пользователя
    query.add_user(input("Логин: "), getpass.getpass("Пароль: "))