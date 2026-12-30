"""Потери из боевого прогона claudeDrone (отчёты 4–6): полная тема, закрытие, сессия без агента."""

from datetime import timedelta

from fastapi.testclient import TestClient

from hiha_agent_chat.adapters.claude_code import stop
from hiha_agent_chat.core import message, registry
from hiha_agent_chat.main import app
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn
from hiha_agent_chat.transports.mcp import server_mcp
from hiha_agent_chat.transports.mcp.broker import Broker

API = "/api/v1"


def _session(role: str, **kwargs) -> int:
    registry.register_agent(AgentIn(id=role, role=role))
    return registry.register_session(SessionIn(agent_id=role, **kwargs)).id


def _stop_topics(role: str) -> list[tuple[int, int]]:
    context = message.agent_context(role).model_dump(mode="json")
    return [(t["id"], t["waiting"]) for t in stop.waiting_topics(context)]


def _hold_is_over(monkeypatch) -> None:
    """Срок удержания прошёл: всё, что ждёт, ждёт дольше него."""
    monkeypatch.setattr(message, "_hold", lambda: timedelta(0))


def _full_topic(monkeypatch):
    """desk ведёт ленту решений и набирает лимит; sim — слушатель первого письма."""
    monkeypatch.setattr(message.get_settings().registry, "topic_message_limit", 3)
    desk, sim, orch = _session("desk"), _session("sim"), _session("orch")
    topic = message.open_topic(desk, "лента")
    fyi = message.send(desk, ["orch"], "решение 1", topic_id=topic, listeners=["sim"])
    message.send(desk, ["orch"], "решение 2", topic_id=topic)
    message.send(desk, ["orch"], "решение 3", topic_id=topic)
    return desk, sim, orch, topic, fyi


def test_listener_gets_the_letter_from_a_full_topic(db, monkeypatch) -> None:
    desk, sim, _, topic, fyi = _full_topic(monkeypatch)
    assert message.pending(sim) == {topic: 1}
    assert _stop_topics("sim") == [(topic, 1)]
    assert message.inbox(sim).id == fyi
    assert message.inbox(sim) is None and _stop_topics("sim") == []


def test_listener_gets_the_letter_after_a_full_topic_is_closed(db, monkeypatch) -> None:
    desk, sim, _, topic, fyi = _full_topic(monkeypatch)
    message.resolve_topic(desk, topic, "итог")
    assert message.inbox(sim).id == fyi and message.inbox(sim) is None


def test_stop_hook_does_not_ask_for_questions_of_a_full_topic(db, monkeypatch) -> None:
    desk, _, orch, topic, _ = _full_topic(monkeypatch)
    # вопросы полной темы получает только открывшая роль: хук не должен просить то, чего inbox не даст
    assert message.inbox(orch) is None and message.pending(orch) == {}
    assert _stop_topics("orch") == []
    answer = _session("orch2")
    other = message.open_topic(answer, "ответы")
    message.send(answer, ["desk"], "1", topic_id=other)
    message.send(answer, ["desk"], "2", topic_id=other)
    message.send(desk, ["orch2"], "3", topic_id=other)  # полная, но desk её не открывал
    assert _stop_topics("desk") == [] and message.pending(desk) == {}
    assert _stop_topics("orch2") == [(other, 1)]  # открывшая роль свои ответы получает


def test_stop_hook_skips_own_letter_of_a_single_session(db) -> None:
    solo = _session("solo")
    topic = message.open_topic(solo, "t")
    message.send(solo, ["solo"], "коллеге", topic_id=topic)
    assert message.inbox(solo) is None and _stop_topics("solo") == []
    _session("solo")  # появилась вторая сессия роли: письмо для неё
    assert message.agent_context("solo").topics[0].waiting == 1


def test_closing_reports_questions_nobody_read(db, monkeypatch) -> None:
    desk, sim, orch = _session("desk"), _session("sim"), _session("orch")
    topic = message.open_topic(desk, "t")
    read = message.send(desk, ["orch"], "вопрос", topic_id=topic, listeners=["sim"])
    lost = message.send(desk, ["sim"], "решение", topic_id=topic)
    message.inbox(orch)  # прочитано: не потеря, в мониторе останется no reply
    assert message.dropped_questions(topic) == []  # тема ещё открыта
    client = TestClient(app)
    broker = Broker("desk", client=client)
    broker.session_id, broker.token = desk, "x"
    monkeypatch.setattr(server_mcp, "broker", broker)
    text = server_mcp.close_topic(topic, "итог")
    assert f"never read and now dropped: message #{lost} to sim" in text
    assert message.dropped_questions(topic) == [(lost, "sim")]
    assert read != lost and message.inbox(sim).id == read  # слушательское доходит, вопрос нет
    assert message.inbox(sim) is None
    quiet = message.open_topic(desk, "без потерь")
    assert "Warning" not in server_mcp.close_topic(quiet, "итог")
    body = client.post(f"{API}/sessions/{desk}/topics/{topic}/close", json={"text_msg": "итог"})
    assert body.json()["dropped"] == [{"message_id": lost, "agent_id": "sim"}]  # повтор запроса


def test_task_for_a_silent_session_goes_to_another_after_hold(db, monkeypatch) -> None:
    # Claude Desktop держит второй процесс того же сервера: он жив, но агент в нём не работает
    twin, live = _session("desk", keepalive=True), _session("desk", keepalive=True)
    orch = _session("orch")
    topic = message.open_topic(orch, "t")
    task = message.send(orch, [], "задача", topic_id=topic, to_sessions=[twin])
    assert message.inbox(live) is None and message.pending(live) == {}
    _hold_is_over(monkeypatch)
    assert message.pending(live) == {topic: 1}
    assert message.inbox(live).id == task
    holder = message.get_message(task).recipients[0]
    assert holder.session_id == live and holder.read_at is not None


def test_answer_for_a_silent_asker_goes_to_another_after_hold(db, monkeypatch) -> None:
    twin, live = _session("desk", keepalive=True), _session("desk", keepalive=True)
    orch = _session("orch")
    topic = message.open_topic(twin, "t")
    question = message.send(twin, ["orch"], "вопрос", topic_id=topic)
    message.inbox(orch)
    answer = message.send(orch, ["desk"], "ответ", reply_to=question)
    more = message.send(orch, ["desk"], "и ещё", topic_id=topic)
    assert message.inbox(live) is None  # тему ведёт спросившая сессия
    _hold_is_over(monkeypatch)
    assert message.inbox(live).id == answer
    assert message.inbox(live).id == more
    message.send(live, ["orch"], "принято", reply_to=more)  # взяла письмо темы — может и писать


def test_fresh_letter_stays_with_the_session_that_leads_the_topic(db) -> None:
    first, second, orch = _session("desk"), _session("desk"), _session("orch")
    topic = message.open_topic(first, "t")
    message.send(first, ["orch"], "вопрос", topic_id=topic)
    fresh = message.send(orch, ["desk"], "новое", topic_id=topic)
    assert message.inbox(second) is None  # срок не вышел: письмо ждёт ту, что ведёт тему
    assert message.inbox(first).id == fresh
