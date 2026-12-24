import httpx
import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from hiha_agent_chat.config import get_settings
from hiha_agent_chat.core import registry
from hiha_agent_chat.main import app
from hiha_agent_chat.transports.mcp import server_mcp
from hiha_agent_chat.transports.mcp.broker import Broker
from hiha_agent_chat.transports.mcp.claude import channel


@pytest.fixture
def agents(db, monkeypatch):
    """Два агента с настоящими токенами: MCP-инструменты ходят в брокер через его HTTP API."""
    monkeypatch.setattr(get_settings().server, "require_token", True)
    client = TestClient(app)
    brokers = {name: Broker(name, client=client) for name in ("dev", "tester")}

    def act_as(name: str) -> Broker:
        server_mcp.broker = brokers[name]
        return brokers[name]

    yield act_as
    server_mcp.broker = None


def test_tools_full_flow(agents) -> None:
    agents("tester").connect()  # у роли tester появляется живая сессия
    dev = agents("dev")
    dev.client.post("/api/v1/agents", json={"id": "ghost", "role": "без сессий"})

    sent = server_mcp.send(to=["tester", "ghost"], text="проверь модуль", topic="Задача 12")
    assert "Отправлено, письмо #1" in sent and "No active sessions of 'ghost'" in sent
    assert "Unknown recipient" in _error(
        lambda: server_mcp.send(to=["nobody"], text="x", topic="t")
    )

    agents("tester")
    assert "tester: tester (сессий online: 1)" in server_mcp.agents()
    assert "Задача 12: 1" in server_mcp.pending()
    got = server_mcp.inbox()
    assert "проверь модуль" in got and "от dev@" in got
    assert server_mcp.inbox() == got  # пока не ответил, то же письмо
    assert "Отправлено" in server_mcp.send(to=["dev"], text="готово", reply_to=1)
    assert server_mcp.inbox() == "Новых писем нет"

    agents("dev")
    assert "готово" in server_mcp.inbox()
    assert "Тема #1: closed" in server_mcp.topic_status(1, status="closed")
    assert "Only the agent that opened" in _error(
        lambda: (agents("tester"), server_mcp.topic_status(1, priority="super"))[1]
    )
    assert "≈" in server_mcp.token_usage() and "проверь модуль" in server_mcp.history()
    assert dev.session_id is not None


def test_broker_reconnects_when_session_was_closed(agents) -> None:
    tester = agents("tester")
    tester.connect()
    old = tester.session_id
    registry.unregister_session(old)  # брокер закрыл сессию, пока клиент молчал

    assert server_mcp.inbox() == "Новых писем нет"  # клиент сам завёл новую сессию
    assert tester.session_id != old


def test_errors_are_readable(agents) -> None:
    agents("dev")
    assert "Нужен topic" in _error(lambda: server_mcp.send(to=["dev"], text="x"))
    assert "Нужен хотя бы" in _error(lambda: server_mcp.send(to=[], text="x", topic="t"))
    server_mcp.broker = Broker("dev", client=httpx.Client(base_url="http://127.0.0.1:1", timeout=1))
    assert "not reachable" in _error(server_mcp.agents)


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_channel_text_and_wait(agents) -> None:
    assert channel.new_mail_text([{"topic_id": 3, "count": 2}], {3: "Задача"}) == (
        "Новая почта: Задача — 2. Вызови inbox."
    )
    tester = agents("tester")
    assert tester.wait(timeout=1) is None
    agents("dev")
    server_mcp.send(to=["tester"], text="ждёт", topic="t")
    assert tester.wait(timeout=5) == [{"topic_id": 1, "count": 1}]


def _error(call) -> str:
    with pytest.raises(ToolError) as e:
        call()
    return str(e.value)
