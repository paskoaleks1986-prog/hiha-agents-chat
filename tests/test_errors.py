from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from hiha_agent_chat import errors
from hiha_agent_chat.clock import utcnow
from hiha_agent_chat.db.init import drop_db
from hiha_agent_chat.main import app
from hiha_agent_chat.models import TopicStatus
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn
from hiha_agent_chat.storage.repositories import chat, registry, user


def _session(role: str) -> int:
    registry.upsert_agent(AgentIn(id=role, role=role))
    now = utcnow()
    return registry.add_session(SessionIn(agent_id=role), now, now + timedelta(hours=1)).id


def test_send_rules(db) -> None:
    a, b = _session("a"), _session("b")
    topic = chat.create_topic("t", "a")
    first = chat.send(a, ["b"], "hi", topic_id=topic)

    bad = [
        (errors.NotFound, lambda: chat.send(999, ["b"], "x", topic_id=topic)),  # нет сессии
        (errors.NotFound, lambda: chat.send(a, ["ghost"], "x", topic_id=topic)),  # нет роли
        (errors.NotFound, lambda: chat.send(a, ["b"], "x", reply_to=999)),
        (errors.NotFound, lambda: chat.send(a, ["b"], "x", topic_id=999)),
        (errors.Invalid, lambda: chat.send(a, [], "x", topic_id=topic)),  # некому
        (errors.Invalid, lambda: chat.send(a, ["b"], "x")),  # ни темы, ни ответа
        (errors.Invalid, lambda: chat.send(a, ["b"], "x", reply_to=first, topic_id=topic + 1)),
        (errors.Forbidden, lambda: chat.set_status(topic, TopicStatus.CLOSED, by="b")),
    ]
    for exc, call in bad:
        with pytest.raises(exc):
            call()

    chat.send(a, ["b", "b"], "дубль получателя не ломает отправку", topic_id=topic)

    registry.set_offline(b, utcnow())
    with pytest.raises(errors.SessionExpired):  # закрытая сессия не работает с чатом
        chat.inbox(b)
    chat.set_status(topic, TopicStatus.CLOSED, by="a")
    with pytest.raises(errors.TopicClosed):
        chat.send(a, ["b"], "x", topic_id=topic)


def test_api_error_shape(db) -> None:
    c = TestClient(app)
    assert c.get("/api/v1/agents/nope").json() == {
        "detail": "Agent 'nope' not found",
        "code": "not_found",
    }
    assert c.post("/api/v1/agents", json={"id": "", "role": "r"}).status_code == 422
    c.post("/api/v1/agents", json={"id": "z", "role": "r", "soul": "S"})
    c.post("/api/v1/agents", json={"id": "z", "role": "r2"})  # повтор без soul не стирает soul
    assert c.get("/api/v1/agents/z").json()["soul"] == "S"
    assert c.post("/api/v1/sessions", json={"agent_id": "z", "pid": -5}).status_code == 422

    sid = c.post("/api/v1/sessions", json={"agent_id": "z"}).json()["id"]
    c.delete(f"/api/v1/sessions/{sid}")
    r = c.post(f"/api/v1/sessions/{sid}/heartbeat")
    assert r.status_code == 409 and r.json()["code"] == "session_expired"


def test_db_not_initialised_is_503_not_500(db) -> None:
    drop_db()  # таблиц нет: раньше это был необработанный OperationalError и 500
    r = TestClient(app).get("/api/v1/agents")
    assert r.status_code == 503 and r.json()["code"] == "storage_unavailable"
    assert "db create" in r.json()["detail"]


def test_monitor_shows_errors(db) -> None:
    _session("a")
    user.add_user("neo", "m")
    c = TestClient(app, follow_redirects=False)
    c.post("/login", data={"username": "neo", "password": "m"})

    r = c.get("/log?topic=abc", headers={"HX-Request": "true"})  # опрос htmx: 200 и текст ошибки
    assert r.status_code == 200 and "Filter &#x27;topic&#x27; must be a number" in r.text
    assert c.get("/log?topic=abc").status_code == 422


def test_huge_ids_and_time_zones_do_not_crash(db) -> None:
    c = TestClient(app)
    big = 10**30
    for url in (f"/api/v1/sessions/{big}", f"/api/v1/messages/{big}", f"/api/v1/topics/{big}"):
        assert c.get(url).status_code == 422
    assert c.get("/api/v1/messages", params={"after_id": big}).status_code == 422
    assert c.post(f"/api/v1/sessions/{big}/inbox").status_code == 422

    # since с часовым поясом: фильтр считается по UTC
    a = _session("a")
    chat.send(a, ["a"], "x", topic_id=chat.create_topic("t", "a"))
    since = (
        utcnow() + timedelta(hours=2)
    ).isoformat() + "+05:00"  # это на 3 часа раньше «сейчас + 2»
    assert len(c.get("/api/v1/messages", params={"since": since}).json()) == 1
