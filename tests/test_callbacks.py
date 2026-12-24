import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from hiha_agent_chat.config import get_settings
from hiha_agent_chat.core import message, notify, registry
from hiha_agent_chat.main import app
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn

API = "/api/v1"


FAIL_FIRST = {"n": 0}  # сколько первых запросов приёмник отвечает 500


@pytest.fixture
def receiver():
    """Локальный приёмник колбэков: собирает присланные тела."""
    got: list[dict] = []
    FAIL_FIRST["n"] = 0

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if FAIL_FIRST["n"] > 0:
                FAIL_FIRST["n"] -= 1
                self.send_response(500)
            else:
                got.append(body)
                self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/cb", got
    server.shutdown()


def _session(role: str) -> int:
    registry.register_agent(AgentIn(id=role, role=role))
    return registry.register_session(SessionIn(agent_id=role)).id


def _wait_for(got: list, count: int, timeout: float = 3.0) -> None:
    end = time.monotonic() + timeout
    while len(got) < count and time.monotonic() < end:
        time.sleep(0.02)


def test_callback_pushes_to_idle_session_only(db, receiver, monkeypatch) -> None:
    monkeypatch.setattr(get_settings().registry, "topic_sessions_per_role", 0)  # две сессии роли
    url, got = receiver
    monkeypatch.setattr(notify, "_delay", lambda: 0.05)
    dev, idle, busy = _session("dev"), _session("tester"), _session("tester")
    registry.set_callback(idle, url)
    topic = message.open_topic(dev, "t")

    message.send(dev, [], "лично занятой", topic_id=topic, to_sessions=[busy])
    message.inbox(busy)  # получила письмо: теперь занята
    registry.set_callback(busy, url + "-busy")  # на этот адрес стучать не должны
    message.send(dev, ["tester"], "первое", topic_id=topic)
    message.send(dev, ["tester"], "второе", topic_id=topic)  # склеится с первым

    _wait_for(got, 1)
    time.sleep(0.3)
    assert len(got) == 1  # занятой не стучали, письма склеены в одно уведомление
    assert got[0]["event"] == "new_mail" and got[0]["session_id"] == idle
    assert got[0]["pending"] == [{"topic_id": topic, "count": 2}]


def test_callback_validation_and_removal(db) -> None:
    c = TestClient(app)
    c.post(f"{API}/agents", json={"id": "dev", "role": "r"})
    sid = c.post(f"{API}/sessions", json={"agent_id": "dev"}).json()["id"]

    for bad in ("http://example.com/x", "ftp://127.0.0.1/x", "not a url"):
        assert c.put(f"{API}/sessions/{sid}/callback", json={"url": bad}).status_code == 422
    ok = c.put(f"{API}/sessions/{sid}/callback", json={"url": "http://127.0.0.1:9/x"})
    assert ok.json()["callback_url"] == "http://127.0.0.1:9/x"
    assert c.delete(f"{API}/sessions/{sid}/callback").json()["callback_url"] is None


def test_delivery_feedback_and_recipient_removal(db, monkeypatch) -> None:
    monkeypatch.setattr(get_settings().registry, "topic_sessions_per_role", 0)  # две сессии роли
    c = TestClient(app)
    dev = _session("dev")
    registry.register_agent(AgentIn(id="ghost", role="r"))  # роль без сессий
    topic = message.open_topic(dev, "t")

    r = c.post(
        f"{API}/sessions/{dev}/messages",
        json={"to": ["ghost", "dev"], "text_msg": "кто-нибудь?", "topic_id": topic},
    )
    delivery = {d["agent_id"]: d for d in r.json()["delivery"]}
    # в роли dev только отправитель, а своё письмо он не получит
    assert delivery["dev"]["online_sessions"] == 0 and "No other" in delivery["dev"]["warning"]
    assert (
        delivery["ghost"]["online_sessions"] == 0
        and "No active sessions" in delivery["ghost"]["warning"]
    )

    mid = r.json()["id"]
    url = f"{API}/sessions/{dev}/messages/{mid}/recipients"
    assert c.delete(f"{url}/ghost").status_code == 200  # некому читать: убрали
    assert [x["agent_id"] for x in c.get(f"{API}/messages/{mid}").json()["recipients"]] == ["dev"]
    assert c.delete(f"{url}/ghost").status_code == 404

    colleague = _session("dev")
    c.post(f"{API}/sessions/{colleague}/inbox")  # коллега по роли взял письмо: убирать поздно
    assert c.delete(f"{url}/dev").status_code == 409
    other = _session("other")
    assert c.delete(f"{API}/sessions/{other}/messages/{mid}/recipients/dev").status_code == 403


def test_wait_returns_only_for_idle_session(db) -> None:
    c = TestClient(app)
    dev, tester = _session("dev"), _session("tester")
    topic = message.open_topic(dev, "t")

    assert c.get(f"{API}/sessions/{tester}/wait", params={"timeout": 1}).status_code == 204
    message.send(dev, ["tester"], "ждёт", topic_id=topic)
    r = c.get(f"{API}/sessions/{tester}/wait", params={"timeout": 5})
    assert r.json() == [{"topic_id": topic, "count": 1, "last_message_id": 1, "full": False}]

    c.post(f"{API}/sessions/{tester}/inbox")  # взял письмо — занят, новые письма не будят
    message.send(dev, ["tester"], "ещё", topic_id=topic)
    assert c.get(f"{API}/sessions/{tester}/wait", params={"timeout": 1}).status_code == 204

    registry.unregister_session(tester)
    assert c.get(f"{API}/sessions/{tester}/wait").json()["code"] == "session_expired"


def test_callback_retries_then_gives_up(db, receiver, monkeypatch) -> None:
    url, got = receiver
    monkeypatch.setattr(notify, "_delay", lambda: 0.02)
    monkeypatch.setattr(notify, "_retry_delay", lambda attempt: 0.05)
    dev, tester = _session("dev"), _session("tester")
    registry.set_callback(tester, url)
    topic = message.open_topic(dev, "t")

    FAIL_FIRST["n"] = 2  # два сбоя, третья попытка проходит
    message.send(dev, ["tester"], "повтор", topic_id=topic)
    _wait_for(got, 1)
    assert len(got) == 1 and registry.get_session(tester).callback_url == url

    FAIL_FIRST["n"] = 10  # приёмник сломан насовсем: после повторов callback снимается
    message.send(dev, ["tester"], "ещё", topic_id=topic)
    end = time.monotonic() + 3
    while registry.get_session(tester).callback_url and time.monotonic() < end:
        time.sleep(0.02)
    assert registry.get_session(tester).callback_url is None  # дальше только опрос


def test_wait_touches_the_session_once_not_every_second(db, monkeypatch) -> None:
    c = TestClient(app)
    tester = _session("tester")
    touched = []
    real = registry.heartbeat
    monkeypatch.setattr(registry, "heartbeat", lambda *a, **kw: touched.append(a) or real(*a, **kw))

    assert c.get(f"{API}/sessions/{tester}/wait", params={"timeout": 3}).status_code == 204
    assert len(touched) == 1  # только вход в ожидание; цикл внутри читает очередь без записи
