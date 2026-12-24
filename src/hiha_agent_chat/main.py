# запуск: hiha_agent_chat server start
import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware

from hiha_agent_chat import __version__, monitor
from hiha_agent_chat.config import get_settings
from hiha_agent_chat.db.init import init_db
from hiha_agent_chat.errors import log
from hiha_agent_chat.transports.http import errors, messages, registry
from hiha_agent_chat.workers import session_scheduler


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        init_db()  # папка + миграции до head; на готовой БД ничего не меняет
    except Exception:
        log.critical("Cannot initialise the database at %s", get_settings().storage.resolved_path)
        raise  # без БД сервер не должен подниматься
    interval = get_settings().registry.expire_check_seconds
    scheduler = asyncio.create_task(session_scheduler.run(interval))
    try:
        yield
    finally:
        scheduler.cancel()
        with suppress(asyncio.CancelledError):
            await scheduler


app = FastAPI(
    title="HiHaAgentChat",
    description="Local message broker for independent AI-agent sessions.",
    version=__version__,
    lifespan=lifespan,
)

app.add_middleware(SessionMiddleware, secret_key=get_settings().secret_key.get_secret_value())
app.include_router(monitor.router)
app.include_router(registry.router)
app.include_router(messages.router)
errors.install(app)


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "hiha-agent-chat", "version": __version__}
