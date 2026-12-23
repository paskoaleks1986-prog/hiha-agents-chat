# запуск: hiha_agent_chat server start
from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware

from hiha_agent_chat import __version__, monitor
from hiha_agent_chat.config import get_settings
from hiha_agent_chat.transports.http import registry

app = FastAPI(
    title="HiHaAgentChat",
    description="Local message broker for independent AI-agent sessions.",
    version=__version__,
)

app.add_middleware(SessionMiddleware,
                   secret_key=get_settings().secret_key.get_secret_value()
)
app.include_router(monitor.router)
app.include_router(registry.router)
registry.add_error_handlers(app)


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "hiha-agent-chat", "version": __version__}
