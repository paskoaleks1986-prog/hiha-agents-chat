from fastapi.testclient import TestClient

from hiha_agent_chat.main import app

API = "/api/v1"


def _session(c: TestClient, role: str) -> int:
    c.post(f"{API}/agents", json={"id": role, "role": role})
    return c.post(f"{API}/sessions", json={"agent_id": role}).json()["id"]


def test_message_api_flow(db) -> None:
    c = TestClient(app)
    dev, tester = _session(c, "dev"), _session(c, "tester")

    topic = c.post(f"{API}/sessions/{dev}/topics", json={"title": "Задача 12"})
    assert topic.status_code == 201 and topic.json()["opened_by"] == "dev"
    tid = topic.json()["id"]

    sent = c.post(
        f"{API}/sessions/{dev}/messages",
        json={
            "to": ["tester"],
            "text_msg": "проверь модуль",
            "topic_id": tid,
            "links": ["http://x"],
        },
    )
    assert sent.status_code == 201 and sent.json()["created_at"].endswith("Z")
    mid = sent.json()["id"]
    assert c.get(f"{API}/sessions/{tester}/pending").json() == [
        {"topic_id": tid, "count": 1, "last_message_id": mid, "full": False}
    ]

    got = c.post(f"{API}/sessions/{tester}/inbox")  # письмо закрепляется за сессией
    assert got.status_code == 200 and got.json()["id"] == mid
    assert got.json()["recipients"][0]["session_id"] == tester
    assert c.post(f"{API}/sessions/{tester}/inbox").json()["id"] == mid  # пока не ответил

    reply = c.post(
        f"{API}/sessions/{tester}/messages",
        json={"to": ["dev"], "text_msg": "готово", "reply_to": mid},
    )
    assert reply.json()["topic_id"] == tid and reply.json()["sender_session_id"] == tester
    assert c.post(f"{API}/sessions/{tester}/inbox").status_code == 204  # ответил, писем нет

    log = c.get(f"{API}/messages", params={"topic_id": tid, "agent_id": "tester"}).json()
    assert [m["text_msg"] for m in log] == ["проверь модуль", "готово"]
    assert c.get(f"{API}/messages/{mid}").json()["id"] == mid

    # токены: у письма есть оценка, итог совпадает с суммой по письмам
    assert all(m["tokens"] > 0 for m in log)
    stats = c.get(f"{API}/messages/tokens", params={"topic_id": tid}).json()
    assert stats == {"total_tokens": sum(m["tokens"] for m in log), "messages": 2}
    assert c.get(f"{API}/messages/tokens", params={"agent_id": "ghost"}).json()["messages"] == 0

    # статус темы меняет только автор
    other = c.patch(f"{API}/sessions/{tester}/topics/{tid}", json={"status": "closed"})
    assert other.status_code == 403 and other.json()["code"] == "forbidden"
    done = c.patch(f"{API}/sessions/{dev}/topics/{tid}", json={"status": "closed"})
    assert done.json()["status"] == "closed" and done.json()["closed_at"].endswith("Z")
    closed = c.post(
        f"{API}/sessions/{dev}/messages",
        json={"to": ["tester"], "text_msg": "ещё", "topic_id": tid},
    )
    assert closed.status_code == 409 and closed.json()["code"] == "topic_closed"


def test_message_api_errors(db) -> None:
    c = TestClient(app)
    dev = _session(c, "dev")
    tid = c.post(f"{API}/sessions/{dev}/topics", json={"title": "t"}).json()["id"]
    body = {"to": ["dev"], "text_msg": "x", "topic_id": tid}

    assert c.post(f"{API}/sessions/999/messages", json=body).status_code == 404  # нет сессии
    assert c.post(f"{API}/sessions/{dev}/messages", json={**body, "to": []}).status_code == 422
    assert (
        c.post(f"{API}/sessions/{dev}/messages", json={**body, "to": ["ghost"]}).status_code == 404
    )
    assert (
        c.post(f"{API}/sessions/{dev}/messages", json={"to": ["dev"], "text_msg": "x"}).status_code
        == 422
    )
    assert (
        c.patch(f"{API}/sessions/{dev}/topics/{tid}", json={"status": "bogus"}).status_code == 422
    )
    assert c.get(f"{API}/messages", params={"limit": 0}).status_code == 422

    c.delete(f"{API}/sessions/{dev}")  # закрытая сессия не работает с чатом
    assert c.post(f"{API}/sessions/{dev}/inbox").json()["code"] == "session_expired"


def test_priority_and_assignment_api(db) -> None:
    c = TestClient(app)
    dev, t1, t2 = _session(c, "dev"), _session(c, "tester"), _session(c, "tester")
    topic = c.post(f"{API}/sessions/{dev}/topics", json={"title": "срочно", "priority": "super"})
    assert topic.json()["priority"] == "super"
    tid = topic.json()["id"]

    # «дать задачу»: письмо закреплено за конкретной сессией
    sent = c.post(
        f"{API}/sessions/{dev}/messages",
        json={"to_sessions": [t2], "text_msg": "лично тебе", "topic_id": tid},
    )
    assert sent.status_code == 201 and sent.json()["recipients"][0]["session_id"] == t2
    assert c.post(f"{API}/sessions/{t1}/inbox").status_code == 204
    assert c.post(f"{API}/sessions/{t2}/inbox").json()["id"] == sent.json()["id"]

    patch = c.patch(f"{API}/sessions/{dev}/topics/{tid}", json={"priority": "normal"})
    assert patch.json()["priority"] == "normal"
    assert c.patch(f"{API}/sessions/{dev}/topics/{tid}", json={}).status_code == 422
    assert (
        c.patch(f"{API}/sessions/{t1}/topics/{tid}", json={"priority": "super"}).status_code == 403
    )
    assert (
        c.post(
            f"{API}/sessions/{dev}/messages", json={"text_msg": "x", "topic_id": tid}
        ).status_code
        == 422
    )


def _send(c: TestClient, sender: int, to: str, text: str, topic_id: int) -> int:
    body = {"to": [to], "text_msg": text, "topic_id": topic_id}
    return c.post(f"{API}/sessions/{sender}/messages", json=body).json()["id"]


def _queue(c: TestClient, session: int) -> list[tuple[int, int, int]]:
    """(тема, писем, самое новое) из pending сессии."""
    rows = c.get(f"{API}/sessions/{session}/pending").json()
    return [(r["topic_id"], r["count"], r["last_message_id"]) for r in rows]


def test_pending_names_the_newest_waiting_letter(db) -> None:
    c = TestClient(app)
    dev, tester = _session(c, "dev"), _session(c, "tester")
    topics = [
        c.post(f"{API}/sessions/{dev}/topics", json={"title": t}).json()["id"] for t in ("a", "b")
    ]
    first = _send(c, dev, "tester", "1", topics[0])
    assert _queue(c, tester) == [(topics[0], 1, first)]
    other = _send(c, dev, "tester", "в другой теме", topics[1])
    second = _send(c, dev, "tester", "2", topics[0])
    assert _queue(c, tester) == [(topics[0], 2, second), (topics[1], 1, other)]
    c.post(f"{API}/sessions/{tester}/inbox")  # берёт первое: новейшее в теме прежнее
    assert _queue(c, tester) == [(topics[0], 2, second), (topics[1], 1, other)]
    waited = c.get(f"{API}/sessions/{dev}/wait", params={"timeout": 1})
    assert waited.status_code == 204  # отправителю ничего не ждать


def test_the_queue_state_differs_after_a_reply_although_the_count_is_the_same(db) -> None:
    """D1 без канала: письмо 2 пришло, пока сессия держала письмо 1. Число то же, письмо другое."""
    c = TestClient(app)
    dev, tester = _session(c, "dev"), _session(c, "tester")
    topic = c.post(f"{API}/sessions/{dev}/topics", json={"title": "t"}).json()["id"]
    first = _send(c, dev, "tester", "1", topic)
    before = c.get(f"{API}/sessions/{tester}/wait", params={"timeout": 1}).json()
    c.post(f"{API}/sessions/{tester}/inbox")
    second = _send(c, dev, "tester", "2", topic)
    c.post(
        f"{API}/sessions/{tester}/messages",
        json={"to": ["dev"], "text_msg": "ответ", "reply_to": first},
    )
    after = c.get(f"{API}/sessions/{tester}/wait", params={"timeout": 1}).json()
    assert [(p["count"], p["last_message_id"]) for p in before] == [(1, first)]
    assert [(p["count"], p["last_message_id"]) for p in after] == [(1, second)]
    assert before != after
