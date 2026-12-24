"""HTTP API /api/v1. Роуты только переводят HTTP в вызовы core.registry и обратно."""

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse

from hiha_agent_chat.core import registry
from hiha_agent_chat.schemas.registry import AgentIn, AgentRead, SessionIn, SessionRead

router = APIRouter(prefix="/api/v1", tags=["registry"])

# синхронные def: сервис блокирующий, FastAPI запускает их в threadpool


@router.post("/agents", response_model=AgentRead, status_code=201)
def create_agent(data: AgentIn):
    return registry.register_agent(data)


@router.get("/agents", response_model=list[AgentRead])
def list_agents():
    return registry.list_agents()


@router.get("/agents/{agent_id}", response_model=AgentRead)
def get_agent(agent_id: str):
    return registry.get_agent(agent_id)


@router.post("/sessions", response_model=SessionRead, status_code=201)
def create_session(data: SessionIn):
    return registry.register_session(data)


@router.get("/sessions", response_model=list[SessionRead])
def list_sessions(agent_id: str | None = None, online: bool = False):
    if online:
        return registry.list_online_sessions(agent_id)
    return registry.list_sessions(agent_id)


@router.get("/sessions/{session_id}", response_model=SessionRead)
def get_session(session_id: int):
    return registry.get_session(session_id)


@router.post("/sessions/{session_id}/heartbeat", response_model=SessionRead)
def heartbeat(session_id: int):
    return registry.heartbeat(session_id)


@router.delete("/sessions/{session_id}", response_model=SessionRead)
def delete_session(session_id: int):
    """Graceful offline. Запись остаётся в истории, в ответе — сессия со статусом offline."""
    return registry.unregister_session(session_id)


def add_error_handlers(app: FastAPI) -> None:
    def handler(code: int):
        def _handle(request: Request, exc: registry.RegistryError):
            return JSONResponse({"detail": str(exc)}, status_code=code)

        return _handle

    app.add_exception_handler(registry.NotFound, handler(404))
    app.add_exception_handler(registry.SessionExpired, handler(409))
