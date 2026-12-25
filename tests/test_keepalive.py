"""Keepalive: живая MCP-сессия держится сама, убитая быстро освобождает письма и место."""

import os
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from hiha_agent_chat.cli import build_parser
from hiha_agent_chat.clock import utcnow
from hiha_agent_chat.config import get_settings
from hiha_agent_chat.core import message, registry
from hiha_agent_chat.db import migrate
from hiha_agent_chat.main import app
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn
from hiha_agent_chat.storage.repositories import user
from hiha_agent_chat.transports.mcp import server_mcp
from hiha_agent_chat.transports.mcp.broker import Broker, BrokerError


def _session(role: str, keepalive: bool = False) -> int:
    registry.register_agent(AgentIn(id=role, role=role))
    return registry.register_session(SessionIn(agent_id=role, keepalive=keepalive)).id


def _left(session_id: int) -> float:
    return (registry.get_session(session_id).lease_expires_at - datetime.now(UTC)).total_seconds()


def _short(monkeypatch, seconds: float) -> None:
    monkeypatch.setattr(get_settings().registry, "keepalive_lease_seconds", seconds)


def _until(check, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while not check():
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


def test_holding_a_letter_does_not_stretch_the_keepalive_lease(db) -> None:
    lead, alive, plain = _session("lead"), _session("dba", True), _session("qa")
    topic = message.open_topic(lead, "t")
    message.send(lead, ["dba", "qa"], "вопрос", topic_id=topic)
    assert message.inbox(alive) and message.inbox(plain)
    assert _left(alive) <= 90
    assert _left(plain) > 3000  # без keepalive всё по-прежнему


def test_ping_extends_but_is_not_activity(db) -> None:
    alive, plain = _session("dba", True), _session("qa")
    before = {s: registry.get_session(s) for s in (alive, plain)}
    time.sleep(0.05)
    for s in before:
        registry.heartbeat(s, ping=True)
    now = registry.get_session(alive)
    assert now.last_activity_at == before[alive].last_activity_at
    assert now.lease_expires_at > before[alive].lease_expires_at
    assert registry.get_session(plain).last_activity_at > before[plain].last_activity_at
    message.pending(alive)  # действие агента активностью считается
    assert registry.get_session(alive).last_activity_at > before[alive].last_activity_at


def test_dead_session_frees_its_letter_and_seat(db, monkeypatch) -> None:
    _short(monkeypatch, 0.5)
    lead, dead = _session("lead"), _session("dba", True)
    spare = _session("dba")
    topic = message.open_topic(lead, "t")
    mid = message.send(lead, ["dba"], "вопрос", topic_id=topic)
    assert message.inbox(dead).id == mid and message.inbox(spare) is None
    time.sleep(0.7)
    assert message.inbox(spare).id == mid
    assert [s.id for s in registry.list_online_sessions("dba")] == [spare]


def test_broker_thread_keeps_the_session_and_stops_on_close(db, monkeypatch) -> None:
    _short(monkeypatch, 0.6)
    broker = Broker("dba", client=TestClient(app), keepalive=True)
    broker.start()
    first = broker.session_id
    time.sleep(1.5)  # больше двух сроков без единого действия агента
    assert registry.get_session(first).status == "online" and broker.session_id == first
    registry.unregister_session(first)  # оператор снял сессию, процесс жив
    assert _until(lambda: broker.session_id not in (None, first))
    assert registry.get_session(broker.session_id).status == "online"
    second = broker.session_id
    broker.close()
    broker._pulse.join(2)
    assert not broker._pulse.is_alive() and len(registry.list_sessions()) == 2
    assert registry.get_session(second).status == "offline"


def test_broker_thread_stops_when_the_runtime_is_gone(db, monkeypatch) -> None:
    _short(monkeypatch, 0.6)
    broker = Broker("dba", client=TestClient(app), keepalive=True)
    real = os.getppid()
    broker.start()
    monkeypatch.setattr(os, "getppid", lambda: real + 1)
    broker._pulse.join(2)
    assert not broker._pulse.is_alive()
    assert _until(lambda: not registry.list_online_sessions())


def test_broker_started_without_server_appears_when_it_is_up(db, capsys) -> None:
    client = TestClient(app)
    down = {"on": True}
    real = client.request

    def request(*a, **kw):
        if down["on"]:
            raise httpx.ConnectError("down")
        return real(*a, **kw)

    client.request = request
    broker = Broker("dba", client=client, keepalive=True)
    broker.heartbeat_seconds = 0.1
    broker.start()
    time.sleep(0.5)
    down["on"] = False
    assert _until(lambda: registry.list_online_sessions("dba"))
    broker.close()
    assert capsys.readouterr().err.count("heartbeat:") == 1  # сбой пишется один раз


def test_server_restart_revives_only_recent_keepalive_sessions(db, monkeypatch) -> None:
    _short(monkeypatch, 0.3)
    alive, gone, plain = _session("a", True), _session("b", True), _session("c")
    registry.unregister_session(gone)
    time.sleep(0.5)
    _short(monkeypatch, 90)
    with TestClient(app):  # старт сервера
        pass
    assert registry.get_session(alive).status == "online"
    assert registry.get_session(gone).status == "offline"
    assert registry.get_session(plain).status == "online"
    later = utcnow() + timedelta(hours=3)
    monkeypatch.setattr(registry, "_now", lambda: later)
    assert registry.revive_after_restart() == 0  # давно истёкшие не оживают


def test_api_mcp_cli_and_monitor(db, monkeypatch) -> None:
    client = TestClient(app)
    client.post("/api/v1/agents", json={"id": "dba", "role": "r"})
    plain = client.post("/api/v1/sessions", json={"agent_id": "dba"}).json()
    auto = client.post("/api/v1/sessions", json={"agent_id": "dba", "keepalive": True}).json()
    assert plain["heartbeat_seconds"] is None and auto["heartbeat_seconds"] == 30
    assert "keepalive" not in client.get(f"/api/v1/sessions/{auto['id']}").json()
    monkeypatch.setenv("AGENT_NAME", "dba")
    monkeypatch.setattr(server_mcp, "broker", None)
    assert server_mcp._broker().keepalive
    monkeypatch.setattr(server_mcp, "broker", None)
    user.add_user("boss", "local-test-password")
    client.post("/login", data={"username": "boss", "password": "local-test-password"})
    assert client.get("/sessions").text.count(">keepalive</span>") == 1


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>proxy</html>"),
        httpx.Response(201, json=["not", "a session"]),
    ],
)
def test_answer_outside_the_protocol_is_reported_with_traceback(db, capsys, response) -> None:
    transport = httpx.MockTransport(lambda request: response)
    broker = Broker("dba", role="r", client=httpx.Client(transport=transport, base_url="http://x"))
    with pytest.raises(BrokerError) as caught:
        broker.connect()
    assert caught.value.code == "bad_response"
    assert "Traceback" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["²", "9" * 5000, "-1", "1e3", "１"])
def test_monitor_filter_rejects_odd_numbers(db, value) -> None:
    client = TestClient(app, raise_server_exceptions=False)
    user.add_user("boss", "local-test-password")
    client.post("/login", data={"username": "boss", "password": "local-test-password"})
    for name in ("topic", "days"):
        assert client.get("/log", params={name: value}).status_code == 422


def test_migration_round_trip(db) -> None:
    session = _session("dba", True)
    migrate.downgrade("e6a2b8d4c031")
    migrate.upgrade()
    migrate.check()
    assert not registry.session_view(session).keepalive


@pytest.mark.parametrize(
    "query",
    [
        "topic_id=18446744073709551616",
        "since=0001-01-01T00:00:00%2B14:00",
        "since=9999-12-31T23:59:59-14:00",
    ],
)
def test_values_outside_the_database_range_are_rejected(db, query) -> None:
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get(f"/api/v1/messages?{query}").status_code == 422
    if "since" in query:
        assert client.get(f"/api/v1/messages/tokens?{query}").status_code == 422


def test_huge_pid_and_bad_port_are_rejected(db) -> None:
    client = TestClient(app, raise_server_exceptions=False)
    client.post("/api/v1/agents", json={"id": "dba", "role": "r"})
    r = client.post("/api/v1/sessions", json={"agent_id": "dba", "pid": 2**63})
    assert r.status_code == 422
    for port in ("0", "65536", "999999", "x"):
        with pytest.raises(SystemExit):
            build_parser().parse_args(["server", "start", "--port", port])


def test_waiting_for_mail_is_not_activity_of_a_keepalive_session(db) -> None:
    """D2: в wait по кругу входит канал, а не агент."""
    alive, plain = _session("dba", True), _session("qa")
    before = {s: registry.get_session(s) for s in (alive, plain)}
    time.sleep(0.05)
    for s in before:
        message.wait_ready(s)
    now = registry.get_session(alive)
    assert now.last_activity_at == before[alive].last_activity_at
    assert now.lease_expires_at > before[alive].lease_expires_at
    assert registry.get_session(plain).last_activity_at > before[plain].last_activity_at


def test_the_wait_tool_of_the_agent_is_still_activity(db, monkeypatch) -> None:
    broker = Broker("dba", client=TestClient(app), keepalive=True)
    broker.connect()
    monkeypatch.setattr(server_mcp, "broker", broker)
    before = registry.get_session(broker.session_id).last_activity_at
    time.sleep(0.05)
    server_mcp.wait(count=1, timeout=1)
    assert registry.get_session(broker.session_id).last_activity_at > before
