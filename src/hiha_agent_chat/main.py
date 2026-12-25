# запуск: hiha server start
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware

from hiha_agent_chat import __version__, monitor
from hiha_agent_chat.config import get_settings
from hiha_agent_chat.core import archive
from hiha_agent_chat.core import registry as registry_core
from hiha_agent_chat.db.init import init_db
from hiha_agent_chat.errors import log
from hiha_agent_chat.transports.http import errors, messages, registry


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        init_db()  # папка + миграции до head; на готовой БД ничего не меняет
    except Exception:
        log.critical("Cannot initialise the database at %s", get_settings().storage.resolved_path)
        raise  # без БД сервер не должен подниматься
    registry_core.revive_after_restart()
    _archive_if_full()
    yield


def _archive_if_full() -> None:
    """Порог писем достигнут — убираем завершённые темы до того, как начнём принимать запросы.

    Сбой архивации не мешает запуску. Печатаем в консоль: владелец должен видеть, куда ушли темы.
    """
    try:
        result = archive.run_if_full()
        state = archive.status()
    except Exception:
        log.exception("Automatic archiving failed")
        print("Archiving failed, the server starts with the full database", flush=True)
        return
    if result:
        print(
            f"Archived {result.topics} topics, {result.messages} messages to {result.path}",
            flush=True,
        )
    if state.crowded:
        print(
            f"Open topics still hold {state.messages - state.finished_messages} of {state.limit} "
            "messages: close the ones that are no longer needed",
            flush=True,
        )


app = FastAPI(
    title="HiHaAgentChat",
    description="Local message broker for independent AI-agent sessions.",
    version=__version__,
    lifespan=lifespan,
)

# имя cookie с портом: браузер делит cookie по адресу без порта, и два брокера на одной машине
# (рабочий и стенд) иначе выбивали бы друг у друга вход в монитор
app.add_middleware(
    SessionMiddleware,
    secret_key=get_settings().secret_key.get_secret_value(),
    session_cookie=f"hiha_session_{get_settings().server.port}",
)
app.include_router(monitor.router)
app.include_router(registry.router)
app.include_router(messages.router)
errors.install(app)


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "hiha-agent-chat", "version": __version__}
