"""Пометка attended: видна человеку (монитор, CLI), не видна агентам, не меняется задним числом."""

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import text

from hiha_agent_chat.cli import main
from hiha_agent_chat.config import get_settings
from hiha_agent_chat.core import archive, message, registry
from hiha_agent_chat.db import migrate, sync_engine
from hiha_agent_chat.main import app
from hiha_agent_chat.models import TopicStatus
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn
from hiha_agent_chat.storage.repositories import user
from hiha_agent_chat.transports.mcp import server_mcp
from hiha_agent_chat.transports.mcp.broker import Broker


def _session(role: str, attended: bool = False) -> int:
    registry.register_agent(AgentIn(id=role, role=role))
    return registry.register_session(SessionIn(agent_id=role, attended=attended)).id


def _talk() -> tuple[int, int, int, int]:
    """(сессия человека, рабочая сессия, тема человека, рабочая тема)."""
    mine, worker = _session("chat", attended=True), _session("dba")
    my_topic = message.open_topic(mine, "вопрос человека")
    other = message.open_topic(worker, "фоновая работа")
    message.send(mine, ["dba"], "из чата", topic_id=my_topic)
    message.send(worker, [], "ответ в чат", topic_id=my_topic, to_sessions=[mine])
    message.send(worker, ["chat"], "фон", topic_id=other)
    return mine, worker, my_topic, other


def test_marks_follow_the_session_that_acted(db) -> None:
    mine, worker, my_topic, other = _talk()
    topics = {t.id: t.attended for t in message.topic_views()}
    assert topics == {my_topic: True, other: False}
    first, reply, background = message.history_views()
    assert [first.attended, reply.attended, background.attended] == [True, False, False]
    # ответ рабочей сессии в чат человека: отправитель не помечен, получатель — помечен
    assert reply.attended_sessions == {mine} and not first.attended_sessions
    registry.unregister_session(mine)
    assert message.history_views()[0].attended  # история не перекрашивается
    assert [s.id for s in registry.top_sessions()] == [worker, mine]  # живые сверху


def test_attended_sessions_come_first_among_the_living(db) -> None:
    old, plain = _session("chat", attended=True), _session("dba")
    assert [s.id for s in registry.top_sessions()] == [old, plain]
    assert [s.id for s in registry.top_sessions(1)] == [old]


def test_agents_never_see_the_mark(db) -> None:
    mine, worker, my_topic, _ = _talk()
    client = TestClient(app)
    answers = [
        client.get(url).text
        for url in (
            "/api/v1/sessions",
            "/api/v1/sessions?online=true",
            f"/api/v1/sessions/{mine}",
            "/api/v1/topics",
            f"/api/v1/topics/{my_topic}",
            "/api/v1/messages",
            "/api/v1/messages/1",
        )
    ]
    answers.append(client.post(f"/api/v1/sessions/{worker}/inbox").text)
    answers.append(client.post(f"/api/v1/sessions/{mine}/heartbeat").text)
    started = client.post("/api/v1/sessions", json={"agent_id": "dba", "attended": True})
    answers.append(started.text)
    assert started.status_code == 201
    assert registry.session_view(started.json()["id"]).attended
    for body in answers:
        assert "attended" not in body and "USER" not in body


def test_mcp_tools_register_from_env_and_hide_the_mark(db, monkeypatch) -> None:
    registry.register_agent(AgentIn(id="chat", role="r"))
    monkeypatch.setenv("AGENT_NAME", "chat")
    monkeypatch.setenv("HIHA_ATTENDED", "true")
    broker = Broker("chat", attended=server_mcp._attended(), client=TestClient(app))
    monkeypatch.setattr(server_mcp, "broker", broker)
    broker.connect()
    first = broker.session_id
    assert registry.session_view(first).attended
    registry.unregister_session(first)  # сессия пропала — новая получает ту же пометку
    server_mcp.open_topic("t")
    assert broker.session_id != first and registry.session_view(broker.session_id).attended
    server_mcp.send(["chat"], "x", topic_id=1)
    for out in (
        server_mcp.sessions(),
        server_mcp.history(),
        server_mcp.topics(),
        server_mcp.inbox(),
    ):
        assert "attended" not in str(out) and "USER" not in str(out)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("", False), ("false", False), ("0", False), (" TRUE ", True), ("1", True)],
)
def test_env_values(monkeypatch, value, expected) -> None:
    monkeypatch.setenv("HIHA_ATTENDED", value)
    assert server_mcp._attended() is expected


def test_env_typo_is_an_error(monkeypatch) -> None:
    monkeypatch.setenv("HIHA_ATTENDED", "ture")
    with pytest.raises(ToolError, match="HIHA_ATTENDED"):
        server_mcp._attended()


def test_monitor_and_cli_show_the_mark(db, capsys, monkeypatch) -> None:
    _talk()
    user.add_user("boss", "local-test-password")
    with TestClient(app) as client:
        client.post("/login", data={"username": "boss", "password": "local-test-password"})
        log = client.get("/log").text
        assert log.count('class="msg attended"') == 1 and "[USER topic]" in log
        assert log.count(">USER</span>") == 2  # отправитель первого письма и получатель ответа
        assert ">USER</span>" in client.get("/sessions").text
        topics = client.get("/topics").text
        assert topics.index("вопрос человека") < topics.index("фоновая работа")
        assert "[USER] вопрос человека" in client.get("/").text

    def run(*argv: str) -> str:
        monkeypatch.setattr("sys.argv", ["hiha", *argv])
        main()
        return capsys.readouterr().out

    assert run("log").count("[USER]") == 2
    assert run("session", "list").count("[USER]") == 1
    assert run("topic", "list").count("[USER]") == 1
    assert "[USER]" in run("session", "start", "chat", "--attended")


def _tables() -> dict[str, str]:
    with sync_engine.connect() as conn:
        return dict(
            conn.execute(text("select name, sql from sqlite_master where type='table'")).all()
        )


def test_migration_keeps_autoincrement_both_ways(db) -> None:
    for step in (lambda: None, lambda: migrate.downgrade("b7c1e9a20f02"), migrate.upgrade):
        step()
        tables = _tables()
        for name in ("agent_sessions", "topics", "messages"):
            assert "AUTOINCREMENT" in tables[name]
    migrate.check()


# --- архивы прошлой схемы ---


@pytest.fixture
def old_archive(db):
    """Настоящий архив прошлой схемы: копия базы, откатанной на ревизию до attended."""
    lead = _session("lead")
    topic = message.open_topic(lead, "старая тема")
    message.send(lead, ["lead"], "старое письмо", topic_id=topic)
    message.set_topic_status(lead, topic, TopicStatus.CLOSED)
    folder = get_settings().storage.resolved_archive_dir
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "test-20260101-000000.db"
    path.unlink(missing_ok=True)
    migrate.downgrade("b7c1e9a20f02")
    with sync_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM INTO :p"), {"p": str(path)})
    migrate.upgrade()
    yield path
    for f in (path, *folder.glob(".cache/*")):
        f.unlink(missing_ok=True)


def test_old_archive_is_read_and_stays_untouched(old_archive) -> None:
    before = old_archive.read_bytes()
    name = old_archive.name
    assert [t.title for t in message.topic_views(name)] == ["старая тема"]
    assert message.history_views(None, name)[0].attended is False
    assert message.token_stats(name).messages == 1
    assert old_archive.read_bytes() == before
    cached = list(old_archive.parent.glob(".cache/*"))
    assert len(cached) == 1
    built = cached[0].stat().st_mtime_ns
    message.list_topics(name)
    assert cached[0].stat().st_mtime_ns == built  # второй раз не строим
    assert [a.name for a in archive.list_archives()] == [name]


def test_replaced_archive_is_prepared_again(old_archive) -> None:
    message.list_topics(old_archive.name)
    first = list(old_archive.parent.glob(".cache/*"))
    old_archive.touch()
    message.list_topics(old_archive.name)
    second = list(old_archive.parent.glob(".cache/*"))
    assert len(second) == 1 and second != first


def test_archive_of_unknown_schema_is_a_readable_error(old_archive) -> None:
    import sqlite3

    from hiha_agent_chat import errors

    conn = sqlite3.connect(old_archive)
    conn.execute("update alembic_version set version_num='ffffffffffff'")
    conn.commit()
    conn.close()
    with pytest.raises(errors.StorageError, match="newer"):
        message.list_topics(old_archive.name)
    assert not list(old_archive.parent.glob(".cache/*"))
