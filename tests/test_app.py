from fastapi.testclient import TestClient

from hiha_agent_chat.main import app
from hiha_agent_chat.storage.repositories import agent_and_session as agents
from hiha_agent_chat.storage.repositories import chat, user


def _agents(*names: str) -> None:
    for n in names:
        agents.add_agent(n, role=n, soul=None, cwd=".")


def test_message_flow(db) -> None:
    _agents("alice", "bob", "carol")
    topic = chat.create_topic("тема")
    first = chat.send("alice", ["bob"], "привет", topic_id=topic)
    reply = chat.send("bob", ["alice"], "ответ", reply_to=first)   # тема берётся у родителя
    chat.send("carol", ["alice"], "c->a", topic_id=topic)

    assert [m.text_msg for m in chat.inbox("bob")] == ["привет"]
    assert chat.inbox("bob") == []                                  # уже прочитано

    msgs = chat.fetch()
    assert [m.id for m in msgs][:2] == [first, reply]
    assert msgs[1].topic_id == topic
    assert msgs[0].recipients[0].read_at is not None                # bob прочитал
    assert [m.text_msg for m in chat.fetch(agent_id="bob")] == ["привет", "ответ"]
    assert [m.text_msg for m in chat.fetch(limit=1)] == ["c->a"]    # самое новое


def test_as_tree(db) -> None:
    _agents("alice", "bob")
    topic = chat.create_topic("t")
    old = chat.send("alice", ["bob"], "старая", topic_id=topic)
    chat.send("alice", ["bob"], "новая", topic_id=topic)
    chat.send("bob", ["alice"], "ответ в старой", reply_to=old)

    rows = chat.as_tree(chat.fetch(), newest_first=True)

    # ветка со свежим ответом выше, ответ вложен глубже родителя
    assert [(d, m.text_msg) for d, m in rows] == [
        (0, "старая"), (1, "ответ в старой"), (0, "новая")]


def test_monitor_login(db) -> None:
    _agents("alice", "bob")
    chat.send("alice", ["bob"], "видно в мониторе", topic_id=chat.create_topic("Тема"))
    user.add_user("neo", "matrix")
    c = TestClient(app, follow_redirects=False)

    assert c.get("/").headers["location"] == "/login"               # без входа не пускает
    assert c.post("/login", data={"username": "neo", "password": "bad"}).status_code == 401
    assert c.post("/login", data={"username": "neo", "password": "matrix"}).status_code == 303

    assert "Тема" in c.get("/").text
    assert "видно в мониторе" in c.get("/log").text
