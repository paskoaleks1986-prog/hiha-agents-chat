"""Стартовый контекст роли: активные темы без текстов писем, только чтение."""

from fastapi.testclient import TestClient

from hiha_agent_chat.config import get_settings
from hiha_agent_chat.core import message, registry
from hiha_agent_chat.db import SyncSessionFactory
from hiha_agent_chat.main import app
from hiha_agent_chat.models import AgentSession, Recipient, TopicPriority, TopicStatus
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn

API = "/api/v1"


def _session(role: str, **kwargs) -> int:
    registry.register_agent(AgentIn(id=role, role=f"Роль {role}"))
    return registry.register_session(SessionIn(agent_id=role, **kwargs)).id


def _context(role: str) -> dict:
    response = TestClient(app).get(f"{API}/agents/{role}/context")
    assert response.status_code == 200
    return response.json()


def test_sender_recipient_listener_and_opener_see_the_topic(db) -> None:
    lead, _dba, _sec, _ = _session("lead"), _session("dba"), _session("sec"), _session("idle")
    topic = message.open_topic(lead, "Решить: отчёты")
    question = message.send(lead, ["dba"], "секретный текст", topic_id=topic, listeners=["sec"])
    empty = message.open_topic(lead, "пустая")  # писем нет, но автор за неё отвечает

    got = _context("dba")
    assert got["agent_id"] == "dba" and got["role"] == "Роль dba" and got["online_sessions"] == 1
    assert got["topics_total"] == 1
    assert got["topics"] == [
        {
            "id": topic,
            "title": "Решить: отчёты",
            "status": "open",
            "priority": "normal",
            "opened_by": "lead",
            "messages": 1,
            "last_message_id": question,
            "last_message_at": got["topics"][0]["last_message_at"],
            "last_sender_id": "lead",
            "waiting": 1,
            "seat_taken": False,
        }
    ]
    assert got["topics"][0]["last_message_at"].endswith("Z")
    # тема без писем идёт последней
    assert [t["id"] for t in _context("lead")["topics"]] == [topic, empty]
    assert _context("lead")["topics"][1]["last_message_id"] is None
    assert _context("sec")["topics"][0]["waiting"] == 0  # от слушателя ответа не ждут
    assert _context("idle") == {
        "agent_id": "idle",
        "role": "Роль idle",
        "online_sessions": 1,
        "topics_total": 0,
        "topics": [],
        "fyi": [],
    }


def test_waiting_drops_when_the_letter_is_taken(db) -> None:
    lead, dba = _session("lead"), _session("dba")
    topic = message.open_topic(lead, "t")
    message.send(lead, ["dba"], "раз", topic_id=topic)
    message.send(lead, ["dba"], "два", topic_id=topic)
    assert _context("dba")["topics"][0]["waiting"] == 2
    message.inbox(dba)
    assert _context("dba")["topics"][0]["waiting"] == 1
    assert _context("dba")["topics"][0]["messages"] == 2


def test_topic_led_by_a_session_of_the_role_is_marked(db, monkeypatch) -> None:
    lead, dba = _session("lead"), _session("dba")
    taken, free = message.open_topic(lead, "занята"), message.open_topic(lead, "свободна")
    message.send(lead, ["dba"], "x", topic_id=taken)
    message.inbox(dba)  # dba держит письмо: место роли в теме занято
    message.send(lead, ["dba"], "y", topic_id=free)
    marks = {t["id"]: t["seat_taken"] for t in _context("dba")["topics"]}
    assert marks == {taken: True, free: False}
    assert {t["seat_taken"] for t in _context("lead")["topics"]} == {True}  # автор ведёт свои
    registry.unregister_session(dba)  # сессия ушла — место свободно
    assert not any(t["seat_taken"] for t in _context("dba")["topics"])
    message.inbox(_session("dba"))
    monkeypatch.setattr(get_settings().registry, "topic_sessions_per_role", 0)  # мест не считаем
    assert not any(t["seat_taken"] for t in _context("dba")["topics"])


def test_only_active_topics(db) -> None:
    lead, _ = _session("lead"), _session("dba")
    ids = {}
    for status in TopicStatus:
        ids[status] = message.open_topic(lead, status.value)
        message.send(lead, ["dba"], "x", topic_id=ids[status])
        if status is TopicStatus.RESOLVED:
            message.resolve_topic(lead, ids[status], "итог")
        elif status is not TopicStatus.OPEN:
            message.set_topic_status(lead, ids[status], status)
    for role in ("lead", "dba"):
        got = _context(role)
        assert {t["id"] for t in got["topics"]} == {
            ids[TopicStatus.OPEN],
            ids[TopicStatus.IN_PROGRESS],
        }
        assert got["topics_total"] == 2


def test_order_and_limit(db) -> None:
    lead, _ = _session("lead"), _session("dba")
    topics = [message.open_topic(lead, f"t{n}") for n in range(message.CONTEXT_TOPICS + 3)]
    for topic in topics:
        message.send(lead, ["dba"], "x", topic_id=topic)
    message.set_topic_priority(lead, topics[1], TopicPriority.SUPER)
    message.send(lead, ["dba"], "свежее", topic_id=topics[0])

    got = _context("dba")
    assert got["topics_total"] == len(topics) and len(got["topics"]) == message.CONTEXT_TOPICS
    shown = [t["id"] for t in got["topics"]]
    # super, затем тема со свежим письмом, затем остальные от новых к старым
    assert shown[:3] == [topics[1], topics[0], topics[-1]]
    assert shown[3:] == sorted(shown[3:], reverse=True)


def test_reading_changes_nothing_and_shows_no_session_data(db, monkeypatch) -> None:
    monkeypatch.setattr(get_settings().server, "require_token", True)
    lead, dba = _session("lead"), _session("dba", attended=True)
    topic = message.open_topic(lead, "t")
    message.send(lead, ["dba"], "текст письма", topic_id=topic, files=["/etc/секрет"])

    def state():
        with SyncSessionFactory() as s:
            sessions = [
                (x.id, x.last_activity_at, x.lease_expires_at, x.ended_at)
                for x in s.query(AgentSession).order_by(AgentSession.id)
            ]
            taken = [(r.message_id, r.session_id, r.read_at) for r in s.query(Recipient)]
            return sessions, taken

    before = state()
    raw = TestClient(app).get(f"{API}/agents/dba/context")  # без токена
    assert raw.status_code == 200 and state() == before
    assert message.inbox(dba).text_msg == "текст письма"  # письмо осталось в очереди
    for hidden in ("текст письма", "секрет", "attended", "token", "session_id", "callback", "pid"):
        assert hidden not in raw.text


def test_sessions_of_the_role_are_counted_and_unknown_role_is_404(db) -> None:
    _session("dba")
    second = _session("dba")
    assert _context("dba")["online_sessions"] == 2
    registry.unregister_session(second)
    assert _context("dba")["online_sessions"] == 1
    missing = TestClient(app).get(f"{API}/agents/nobody/context")
    assert missing.status_code == 404 and missing.json()["code"] == "not_found"
