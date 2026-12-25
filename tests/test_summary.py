"""Слушатели и закрытие темы итогом автора."""

import pytest
from fastapi.testclient import TestClient

from hiha_agent_chat import errors
from hiha_agent_chat.cli.msglog import fmt
from hiha_agent_chat.core import message, registry
from hiha_agent_chat.db import migrate
from hiha_agent_chat.main import app
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn
from hiha_agent_chat.storage.repositories import user
from hiha_agent_chat.transports.mcp import server_mcp
from hiha_agent_chat.transports.mcp.broker import Broker

API = "/api/v1"


def _session(role: str) -> int:
    registry.register_agent(AgentIn(id=role, role=role))
    return registry.register_session(SessionIn(agent_id=role)).id


def _team():
    lead, dba, sec = _session("lead"), _session("dba"), _session("security")
    return lead, dba, sec, message.open_topic(lead, "t")


def test_listener_reads_once_and_is_never_held(db) -> None:
    lead, dba, sec, topic = _team()
    mid = message.send(lead, ["dba"], "вопрос", topic_id=topic, listeners=["security"])
    assert message.inbox(sec).id == mid
    assert message.inbox(sec) is None and message.pending(sec) == {}
    assert message.wait_ready(sec) is None
    registry.unregister_session(sec)  # прочитанное слушателем никому не переходит
    assert message.inbox(_session("security")) is None
    assert message.inbox(dba).id == mid and message.inbox(dba).id == mid  # от dba ждут ответ


def test_message_only_for_listeners(db) -> None:
    lead, _, sec, topic = _team()
    mid = message.send(lead, [], "к сведению", topic_id=topic, listeners=["security"])
    assert message.inbox(sec).id == mid
    with pytest.raises(errors.Invalid):
        message.send(lead, ["dba"], "x", topic_id=topic, listeners=["dba"])
    with pytest.raises(errors.NotFound):
        message.send(lead, ["dba"], "x", topic_id=topic, listeners=["nobody"])


def test_summary_drops_questions_but_keeps_fyi(db, monkeypatch) -> None:
    lead, dba, sec, topic = _team()
    message.send(lead, ["dba"], "вопрос", topic_id=topic, listeners=["security"])
    message.inbox(dba)  # держит неотвеченное
    noisy = []
    monkeypatch.setattr(message.notify, "notify_new_mail", lambda *a: noisy.append(a))
    total = message.resolve_topic(lead, topic, "делаем A")
    assert noisy == []
    # вопрос снят; письмо «к сведению» слушатель всё равно получает, итог темы — нет
    assert message.inbox(dba) is None and message.pending(dba) == {}
    assert message.wait_ready(dba) is None
    assert message.inbox(sec).text_msg == "вопрос"
    assert message.inbox(sec) is None and message.pending(sec) == {}
    found = message.get_topic(topic)
    assert found.status == "resolved" and found.closing_message_id == total
    summary = message.history_views(topic_id=topic)[-1]
    assert summary.summary and {r.agent_id for r in summary.recipients} == {"dba", "security"}
    assert not any(r.need_answer for r in summary.recipients) and not summary.waiting
    # закрыть с открытыми вопросами можно, но видно, кто не ответил
    question = message.history_views(topic_id=topic)[0]
    assert question.closed and question.waiting == {"dba"}
    assert "no reply" in fmt(question, None)
    assert message.resolve_topic(lead, topic, "делаем A") == total  # повтор запроса
    with pytest.raises(errors.TopicClosed):
        message.resolve_topic(lead, topic, "другое")
    # открыли снова: прежний итог итогом быть перестаёт
    message.set_topic_status(lead, topic, "open")
    assert message.get_topic(topic).closing_message_id is None


def test_only_the_opener_role_resolves_and_past_the_limit(db, monkeypatch) -> None:
    lead, dba, _, topic = _team()
    message.send(lead, ["dba"], "вопрос", topic_id=topic)
    with pytest.raises(errors.Forbidden):
        message.resolve_topic(dba, topic, "не моё")
    monkeypatch.setattr(message.get_settings().registry, "topic_message_limit", 1)
    second = _session("lead")
    with pytest.raises(errors.TopicSeat):  # тему ведёт первая сессия
        message.resolve_topic(second, topic, "перехват")
    registry.unregister_session(lead)
    assert message.resolve_topic(second, topic, "итог преемника")


def test_waiting_marks_follow_answers(db) -> None:
    lead, dba, _, topic = _team()
    question = message.send(lead, ["dba", "security"], "вопрос", topic_id=topic)
    assert message.history_views()[0].waiting == {"dba", "security"}
    message.inbox(dba)
    assert message.history_views()[0].waiting == {"dba", "security"}  # взял, не ответил
    message.send(dba, ["lead"], "ответ", reply_to=question)
    assert message.history_views()[0].waiting == {"security"}
    # ответ автору темы ответа не ждёт, а уточнение от автора — ждёт
    reply = message.history_views()[-1]
    assert not reply.waiting
    message.send(lead, ["dba"], "уточни", reply_to=reply.id)
    assert message.history_views()[-1].waiting == {"dba"}
    assert "…awaiting" in fmt(message.history_views()[0], None)


def test_api_mcp_and_monitor(db, monkeypatch) -> None:
    lead, dba, sec, topic = _team()
    client = TestClient(app)
    broker = Broker("lead", client=client)
    monkeypatch.setattr(server_mcp, "broker", broker)
    server_mcp.send(["dba"], "вопрос", topic_id=topic, listeners=["security"])
    monkeypatch.setattr(server_mcp, "broker", Broker("security", client=client))
    assert "you are a listener" in server_mcp.inbox()
    monkeypatch.setattr(server_mcp, "broker", broker)
    with pytest.raises(Exception, match="close_topic"):
        server_mcp.topic_status(topic, status="resolved")
    assert "summary" in server_mcp.close_topic(topic, "делаем A")
    assert "[summary: message #2]" in server_mcp.topics(active_only=False)
    url = f"{API}/sessions/{dba}/topics/{topic}/close"
    assert client.post(url, json={"text_msg": "x"}).status_code == 403
    assert client.post(url, json={"text_msg": "x", "status": "open"}).status_code == 422
    user.add_user("boss", "local-test-password")
    client.post("/login", data={"username": "boss", "password": "local-test-password"})
    log = client.get("/log").text
    assert ">SUMMARY</span>" in log and ">listener</span>" in log
    assert "no reply" in log and "awaiting reply" not in log


def test_migration_round_trip_keeps_old_letters_needing_an_answer(db) -> None:
    lead, _, _, topic = _team()
    message.send(lead, ["dba"], "старое", topic_id=topic)
    migrate.downgrade("d5f1a7c3b920")
    migrate.upgrade()
    migrate.check()
    assert message.history(None)[0].recipients[0].need_answer
