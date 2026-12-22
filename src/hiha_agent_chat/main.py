# main.py, запуск: uvicorn main:app
import os
import secrets

from starlette.middleware.sessions import SessionMiddleware

from hiha_agent_chat import __version__
# это мы добавим
from .transports.http.routes import api
from  monitor import monitor

app = FastAPI(
    title="HiHaAgentChat",
    description="Local message broker for independent AI-agent sessions.",
    version=__version__,
)

app.add_middleware(SessionMiddleware,
                   secret_key=os.getenv("SECRET_KEY") or secrets.token_hex(32))

app.include_router(api.router)
app.include_router(monitor.router)


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "hiha-agent-chat", "version": __version__}
