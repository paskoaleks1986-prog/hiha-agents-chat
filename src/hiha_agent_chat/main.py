from fastapi import FastAPI # type: ignore

from hiha_agent_chat import __version__

app = FastAPI(
    title="HiHaAgentChat",
    description="Local message broker for independent AI-agent sessions.",
    version=__version__,
)


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "hiha-agent-chat", "version": __version__}


№№№№№№№№№№№№№№№№№№№3
# main.py, запуск: uvicorn main:app
import os
import secrets

from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware

import api
import monitor

app = FastAPI()
app.add_middleware(SessionMiddleware,
                   secret_key=os.getenv("SECRET_KEY") or secrets.token_hex(32))
app.include_router(api.router)
app.include_router(monitor.router)