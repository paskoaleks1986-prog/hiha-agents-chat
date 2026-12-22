# main.py, запуск: uvicorn main:app
import secrets

from starlette.middleware.sessions import SessionMiddleware

from hiha_agent_chat import __version__
# это мы добавим
from .transports.http.routes import api
from  hiha_agent_chat.core.monitor import monitor
from hiha_agent_chat.config import get_settings

app = FastAPI(
    title="HiHaAgentChat",
    description="Local message broker for independent AI-agent sessions.",
    version=__version__,
)

app.add_middleware(SessionMiddleware,
                   secret_key=get_settings().secret_key.get_secret_value()
)
app.include_router(api.router)
app.include_router(monitor.router)


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "hiha-agent-chat", "version": __version__}
