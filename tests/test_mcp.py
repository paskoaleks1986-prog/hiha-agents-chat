import time
from concurrent.futures import ThreadPoolExecutor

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
    assert "Sent, message #1" in sent and "No active sessions of 'ghost'" in sent
    assert "Unknown recipient" in _error(
        lambda: server_mcp.send(to=["nobody"], text="x", topic="t")
    )

    agents("tester")
    assert "tester (this is you): tester (sessions online: 1)" in server_mcp.agents()
    assert "Задача 12: 1" in server_mcp.pending()
    got = server_mcp.inbox()
    assert "проверь модуль" in got and "from dev (session " in got
    assert server_mcp.inbox() == got  # пока не ответил, то же письмо
    assert "Sent" in server_mcp.send(to=["dev"], text="готово", reply_to=1)
    assert server_mcp.inbox() == "No new messages"

    agents("dev")
    assert "готово" in server_mcp.inbox()
    assert "Topic #1: closed" in server_mcp.topic_status(1, status="closed")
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

    assert server_mcp.inbox() == "No new messages"  # клиент сам завёл новую сессию
    assert tester.session_id != old


def test_errors_are_readable(agents) -> None:
    agents("dev")
    assert "topic is required" in _error(lambda: server_mcp.send(to=["dev"], text="x"))
    assert "At least one recipient" in _error(lambda: server_mcp.send(to=[], text="x", topic="t"))
    server_mcp.broker = Broker("dev", client=httpx.Client(base_url="http://127.0.0.1:1", timeout=1))
    assert "not reachable" in _error(server_mcp.agents)


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_channel_text_and_wait(agents) -> None:
    assert channel.new_mail_text([{"topic_id": 3, "count": 2}], {3: "Задача"}) == (
        "New mail: Задача — 2. Call inbox."
    )
    tester = agents("tester")
    assert tester.wait(timeout=1) is None
    agents("dev")
    server_mcp.send(to=["tester"], text="ждёт", topic="t")
    assert tester.wait(timeout=5) == [{"topic_id": 1, "count": 1, "full": False}]


def _error(call) -> str:
    with pytest.raises(ToolError) as e:
        call()
    return str(e.value)


def test_parallel_calls_register_one_session(agents) -> None:
    dev = agents("dev")
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: dev.pending(), range(16)))
    assert [s.agent_id for s in registry.list_online_sessions()] == ["dev"]

    registry.unregister_session(dev.session_id)  # потеряли сессию: замена тоже одна
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: dev.pending(), range(16)))
    assert len(registry.list_online_sessions()) == 1


def test_closed_broker_does_not_register_again(agents) -> None:
    dev = agents("dev")
    dev.start()
    assert len(registry.list_online_sessions()) == 1
    dev.close()
    assert registry.list_online_sessions() == []
    assert "shutting down" in _error(server_mcp.pending)
    assert registry.list_online_sessions() == []


def test_start_survives_unreachable_broker(capsys) -> None:
    offline = Broker("dev", client=httpx.Client(base_url="http://127.0.0.1:1", timeout=1))
    offline.start()
    assert offline.session_id is None and "not reachable" in capsys.readouterr().err


def test_topics_and_topic_history(agents) -> None:
    agents("tester").connect()
    agents("dev")
    server_mcp.send(to=["tester"], text="про первую", topic="Первая")
    server_mcp.send(to=["tester"], text="про вторую", topic="Вторая")
    server_mcp.close_topic(1, "решено")

    assert server_mcp.topics() == "#2 Вторая — open, normal, opened by dev"
    assert "#1 Первая [summary: message #3] — resolved" in server_mcp.topics(active_only=False)
    assert "про вторую" in server_mcp.history(topic_id=2)
    assert "про первую" not in server_mcp.history(topic_id=2)


def test_failed_send_leaves_no_open_topic(agents) -> None:
    agents("dev")
    _error(lambda: server_mcp.send(to=["nobody"], text="x", topic="t"))
    assert server_mcp.topics() == "No topics"


def test_channel_meta_has_only_strings() -> None:
    meta = channel.new_mail_meta([{"topic_id": 3, "count": 2}, {"topic_id": 5, "count": 1}])
    assert meta == {"letters": "3", "topic_ids": "3,5"}


def test_wait_counts_letters_without_taking_them(agents) -> None:
    agents("tester").connect()
    agents("dev").connect()
    server_mcp.send(to=["tester"], text="раз", topic="t")
    agents("tester")
    assert server_mcp.wait(count=1, timeout=1) == "Messages waiting: 1"
    assert server_mcp.wait(count=2, timeout=1) == "Messages waiting: 1 of 2"
    assert "раз" in server_mcp.inbox()


def test_wait_does_not_hope_for_answers_in_a_full_topic(agents, monkeypatch) -> None:
    monkeypatch.setattr(get_settings().registry, "topic_message_limit", 2)
    agents("tester").connect()
    agents("dev")
    server_mcp.send(to=["tester"], text="вопрос", topic="t")
    agents("tester")
    server_mcp.send(to=["dev"], text="мнение", reply_to=1)  # письмо 2: лимит
    agents("dev")
    started = time.monotonic()
    answer = server_mcp.wait(count=2, timeout=20)
    assert time.monotonic() - started < 5
    assert "1 of 2" in answer and "#1" in answer and "close_topic" in answer
    assert "мнение" in server_mcp.inbox()
    server_mcp.close_topic(1, "итог")


def test_given_role_updates_existing_agent(agents) -> None:
    client = agents("dev").client
    agents("dev").connect()
    Broker("dev", role="Архитектор БД", client=client).connect()
    assert registry.get_agent("dev").role == "Архитектор БД"


def test_instructions_tell_the_agent_who_it_is() -> None:
    text = server_mcp.instructions("dba", "Специалист по БД")
    assert "Your name in the broker: dba. Your role: Специалист по БД." in text
