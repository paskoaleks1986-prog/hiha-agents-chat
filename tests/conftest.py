import os
import tempfile
from pathlib import Path

# Должно выполниться ДО импорта hiha_agent_chat: движки создаются при импорте.
_TMP = Path(tempfile.mkdtemp(prefix="hiha_test_"))
os.environ["HIHA_STORAGE__PATH"] = str(_TMP / "sub" / "test.db")
os.environ["HIHA_SERVER__REQUIRE_TOKEN"] = "false"  # токены проверяет отдельный тест test_auth


import pytest  # noqa: E402


@pytest.fixture
def db():
    """Чистая БД с миграциями на время теста."""
    from hiha_agent_chat.db.init import drop_db, init_db

    drop_db()
    init_db()
    yield
    drop_db()


@pytest.fixture
def agents(db, monkeypatch):
    """Два агента с настоящими токенами: MCP-инструменты ходят в брокер через его HTTP API."""
    from fastapi.testclient import TestClient

    from hiha_agent_chat.config import get_settings
    from hiha_agent_chat.main import app
    from hiha_agent_chat.transports.mcp import server_mcp
    from hiha_agent_chat.transports.mcp.broker import Broker

    monkeypatch.setattr(get_settings().server, "require_token", True)
    client = TestClient(app)
    brokers = {name: Broker(name, client=client) for name in ("dev", "tester")}

    def act_as(name: str) -> Broker:
        server_mcp.broker = brokers[name]
        return brokers[name]

    yield act_as
    server_mcp.broker = None
