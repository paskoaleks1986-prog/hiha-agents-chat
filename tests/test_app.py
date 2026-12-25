import html
import re
from datetime import timedelta

from fastapi.testclient import TestClient

from hiha_agent_chat.clock import utcnow
from hiha_agent_chat.config import get_settings
from hiha_agent_chat.core import message
from hiha_agent_chat.main import app
from hiha_agent_chat.models import TopicStatus
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn
from hiha_agent_chat.storage.repositories import chat, registry, user


def _session(role: str) -> int:
    """Роль (создаётся при необходимости) и её новая живая сессия."""
    registry.upsert_agent(AgentIn(id=role, role=role))
    now = utcnow()
    return registry.add_session(SessionIn(agent_id=role), now, now + timedelta(hours=1)).id


def test_message_flow(db) -> None:
    alice, bob = _session("alice"), _session("bob")
    topic = chat.create_topic("тема", "alice")
    first = chat.send(alice, ["bob"], "привет", topic_id=topic)

    assert chat.inbox(bob).text_msg == "привет"
    assert chat.inbox(bob).id == first  # пока не ответил, письмо остаётся за ним
    reply = chat.send(bob, ["alice"], "ответ", reply_to=first)  # тема берётся у родителя
    assert chat.inbox(bob) is None  # ответил, письмо закрыто

    msgs = chat.fetch()
    assert [m.id for m in msgs] == [first, reply]
    assert msgs[1].topic_id == topic and msgs[1].sender_id == "bob"
    assert msgs[0].recipients[0].read_at is not None
    assert [m.text_msg for m in chat.fetch(agent_id="bob")] == ["привет", "ответ"]


def test_inbox_claims_and_reclaims(db) -> None:
    dev, t1, t2 = _session("dev"), _session("tester"), _session("tester")
    topic = chat.create_topic("задачи", "dev")
    m1 = chat.send(dev, ["tester"], "задача 1", topic_id=topic)
    m2 = chat.send(dev, ["tester"], "задача 2", topic_id=topic)

    assert chat.pending(t1) == {topic: 2}
    assert chat.inbox(t1).id == m1  # FIFO: самое старое
    assert chat.inbox(t2).id == m2  # m1 закреплено за t1
    assert chat.inbox(t1).id == m1  # свои письма отдаются первыми

    chat.send(t1, ["dev"], "готово 1", reply_to=m1)
    assert chat.inbox(t1) is None  # m2 у живой t2

    registry.set_offline(t2, utcnow())  # t2 закрылась, не ответив
    assert chat.inbox(t1).id == m2  # брошенное письмо перехвачено

    chat.set_status(topic, TopicStatus.CLOSED, by="dev")
    assert chat.inbox(t1) is None and chat.pending(t1) == {}  # в закрытой теме писем не раздаём


def test_as_tree(db) -> None:
    alice, bob = _session("alice"), _session("bob")
    topic = chat.create_topic("t", "alice")
    old = chat.send(alice, ["bob"], "старая", topic_id=topic)
    chat.send(alice, ["bob"], "новая", topic_id=topic)
    chat.send(bob, ["alice"], "ответ в старой", reply_to=old)

    rows = message.as_tree(chat.fetch(), newest_first=True)

    # ветка со свежим ответом выше, ответ вложен глубже родителя
    assert [(d, m.text_msg) for d, m in rows] == [
        (0, "старая"),
        (1, "ответ в старой"),
        (0, "новая"),
    ]


def test_monitor_login(db) -> None:
    alice = _session("alice")
    _session("bob")
    chat.send(alice, ["bob"], "видно в мониторе", topic_id=chat.create_topic("Тема", "alice"))
    user.add_user("neo", "matrix")
    c = TestClient(app, follow_redirects=False)

    assert c.get("/").headers["location"] == "/login"  # без входа не пускает
    assert c.post("/login", data={"username": "neo", "password": "bad"}).status_code == 401
    entered = c.post("/login", data={"username": "neo", "password": "matrix"})
    assert entered.status_code == 303
    port = (
        get_settings().server.port
    )  # у каждого порта своя cookie: два брокера не мешают друг другу
    assert f"hiha_session_{port}=" in entered.headers["set-cookie"]

    assert "Тема" in c.get("/").text
    log = c.get("/log").text
    assert (
        "видно в мониторе" in log and "alice@1" in log and "bob" in log
    )  # отправитель с номером сессии
    assert "tok." in log and "total: 1 messages" in log  # токены у письма и итоги
    assert "alice" in c.get("/sessions").text and "online" in c.get("/sessions").text


def test_login_is_throttled(db) -> None:
    from hiha_agent_chat import monitor

    monitor._failures.clear()
    user.add_user("neo", "matrix")
    c = TestClient(app, follow_redirects=False)
    bad = {"username": "neo", "password": "bad"}

    assert [c.post("/login", data=bad).status_code for _ in range(monitor.MAX_FAILS)] == [401] * 5
    r = c.post(
        "/login", data={"username": "neo", "password": "matrix"}
    )  # верный пароль тоже закрыт
    assert r.status_code == 429 and "Retry-After" in r.headers
    monitor._failures.clear()
    assert c.post("/login", data={"username": "neo", "password": "matrix"}).status_code == 303


def test_monitor_log_is_paged_by_message_id(db) -> None:
    """Журнал по страницам: без пропусков и повторов, новые письма страницы не сдвигают."""
    alice = _session("alice")
    _session("bob")
    topic, other = chat.create_topic("Тема", "alice"), chat.create_topic("Другая", "alice")
    ids = [chat.send(alice, ["bob"], f"письмо {n}", topic_id=topic) for n in range(120)]
    chat.send(alice, ["bob"], "в другой теме", topic_id=other)
    user.add_user("neo", "matrix")
    c = TestClient(app, follow_redirects=False)
    c.post("/login", data={"username": "neo", "password": "matrix"})

    def shown(html: str) -> list[int]:
        return [int(n) for n in re.findall(r"<span>#(\d+)</span>", html)]  # подпись под письмом

    query = {"topic": str(topic)}
    first = c.get("/log", params=query).text
    assert shown(first) == ids[-1:-51:-1]  # 50 самых новых, свежие сверху
    anchor = re.search(r'id="anchor" value="(\d+)"', first).group(1)
    assert int(anchor) == ids[-51] and "filtered: <b>120</b> messages" in first
    older = html.unescape(re.search(r'class="btn older" hx-get="([^"]+)"', first).group(1))
    assert f"topic={topic}" in older  # фильтр уходит в ссылку на историю

    new = chat.send(alice, ["bob"], "новое", topic_id=topic)
    live = c.get("/log", params={**query, "anchor": anchor}).text
    assert shown(live) == [new, *ids[-1:-51:-1]]  # живая часть выросла, а не сдвинулась
    assert 'id="anchor"' not in live and 'class="btn older"' not in live  # якорь и история на месте

    seen = shown(live)
    while older:
        page = c.get(older).text
        seen += shown(page)
        link = re.search(r'class="btn older" hx-get="([^"]+)"', page)
        older = html.unescape(link.group(1)) if link else None
    assert seen == [new, *reversed(ids)]  # вся тема: без пропусков, повторов и чужой темы

    assert (
        'class="btn older"' not in c.get("/log", params={"topic": str(other)}).text
    )  # всё на странице
    assert c.get("/log", params={"anchor": "0"}).status_code == 200
    for bad in ({"anchor": "x"}, {"before": "x"}, {"before": "9" * 30}):
        assert c.get("/log", params=bad).status_code == 422
    assert f'data-topic="{topic}"' in first and f'data-topic="{topic}"' in c.get("/topics").text


def test_monitor_shows_the_topic_once_and_colors_roles_by_registration(db) -> None:
    """Тема — разделитель над письмами, а не подпись каждого; цвет роли постоянный."""
    for role in ("zoe", "аналитик", "bob"):  # не по алфавиту и не только латиница
        _session(role)
    zoe = 1
    first, second = chat.create_topic("Первая", "zoe"), chat.create_topic("Вторая", "zoe")
    chat.send(zoe, ["bob"], "раз", topic_id=first)
    chat.send(zoe, ["аналитик"], "два", topic_id=first)
    chat.send(zoe, ["bob"], "три", topic_id=second)
    user.add_user("neo", "matrix")
    c = TestClient(app, follow_redirects=False)
    c.post("/login", data={"username": "neo", "password": "matrix"})

    log = c.get("/log").text
    assert log.count('class="topic-line"') == 2  # три письма, две темы
    assert log.index("Вторая") < log.index("три") < log.index("Первая") < log.index("два")
    assert log.count('class="msg" data-c="0"') == 3  # отправитель zoe зарегистрирован первым
    colors = dict(re.findall(r'class="to" data-c="(\d)">\s*<span class="agent">(\w+)', log))
    assert colors == {"1": "аналитик", "2": "bob"}
    sessions = c.get("/sessions").text
    assert 'data-c="2">bob@3' in sessions
    _session("новая")  # новая роль чужие цвета не сдвигает
    sessions = c.get("/sessions").text
    assert 'data-c="2">bob@3' in sessions and 'data-c="3">новая@4' in sessions
    for n in range(8):  # девятая роль берёт цвет по кругу
        _session(f"r{n}")
    assert 'data-c="3">r7@12' in c.get("/sessions").text
