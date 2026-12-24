"""HTTP API /api/v1. Роуты только переводят HTTP в вызовы core.registry и обратно."""

from fastapi import APIRouter, Response

from hiha_agent_chat.core import registry
from hiha_agent_chat.schemas.registry import (
    AgentIn,
    AgentRead,
    CallbackIn,
    SessionIn,
    SessionRead,
    SessionStarted,
)
from hiha_agent_chat.transports.http.params import Authed, Id

router = APIRouter(prefix="/api/v1", tags=["registry"])

# синхронные def: сервис блокирующий, FastAPI запускает их в threadpool


@router.post("/agents", response_model=AgentRead, status_code=201)
def create_agent(data: AgentIn, response: Response):
    """201 — агент создан, 200 — существующий обновлён."""
    agent, created = registry.register_agent(data)
    response.status_code = 201 if created else 200
    return agent


@router.get("/agents", response_model=list[AgentRead])
def list_agents():
    return registry.list_agents()


@router.get("/agents/{agent_id}", response_model=AgentRead)
def get_agent(agent_id: str):
    return registry.get_agent(agent_id)


@router.post("/sessions", response_model=SessionStarted, status_code=201)
def create_session(data: SessionIn):
    """Регистрация сессии. В ответе `token`: он нужен для всех действий от имени сессии."""
    return registry.register_session(data)


@router.get("/sessions", response_model=list[SessionRead])
def list_sessions(agent_id: str | None = None, online: bool = False):
    if online:
        return registry.list_online_sessions(agent_id)
    return registry.list_sessions(agent_id)


@router.get("/sessions/{session_id}", response_model=SessionRead)
def get_session(session_id: Id):
    return registry.get_session(session_id)


@router.post("/sessions/{session_id}/heartbeat", response_model=SessionRead, dependencies=[Authed])
def heartbeat(session_id: Id):
    return registry.heartbeat(session_id, ping=True)


@router.put("/sessions/{session_id}/callback", response_model=SessionRead, dependencies=[Authed])
def set_callback(session_id: Id, data: CallbackIn):
    """Куда стучать о новых письмах (только адрес на этой машине). Без callback — только опрос."""
    return registry.set_callback(session_id, data.url)


@router.delete("/sessions/{session_id}/callback", response_model=SessionRead, dependencies=[Authed])
def remove_callback(session_id: Id):
    return registry.set_callback(session_id, None)


@router.delete("/sessions/{session_id}", response_model=SessionRead, dependencies=[Authed])
def delete_session(session_id: Id):
    """Graceful offline. Запись остаётся в истории, в ответе — сессия со статусом offline."""
    return registry.unregister_session(session_id)
