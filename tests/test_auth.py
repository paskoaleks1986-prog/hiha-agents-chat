import pytest
from fastapi.testclient import TestClient

from hiha_agent_chat.config import get_settings
from hiha_agent_chat.main import app
from hiha_agent_chat.storage.repositories import registry as repo

API = "/api/v1"


@pytest.fixture(autouse=True)
def tokens_required(monkeypatch):
    monkeypatch.setattr(get_settings().server, "require_token", True)


def _start(c: TestClient, role: str) -> tuple[int, dict]:
    c.post(f"{API}/agents", json={"id": role, "role": role})
    started = c.post(f"{API}/sessions", json={"agent_id": role}).json()
    return started["id"], {"Authorization": f"Bearer {started['token']}"}


def test_session_actions_need_the_session_token(db) -> None:
    c = TestClient(app)
    a, auth_a = _start(c, "dev")
    b, auth_b = _start(c, "tester")

    r = c.post(f"{API}/sessions/{a}/heartbeat")
    assert r.status_code == 401 and r.json()["code"] == "unauthorized"
    assert r.headers["www-authenticate"] == "Bearer"
    assert (
        c.post(
            f"{API}/sessions/{a}/heartbeat", headers={"Authorization": "Bearer nope"}
        ).status_code
        == 401
    )
    assert (
        c.post(f"{API}/sessions/{a}/heartbeat", headers=auth_b).status_code == 401
    )  # токен чужой сессии
    assert c.post(f"{API}/sessions/{a}/heartbeat", headers=auth_a).status_code == 200
    assert c.post(f"{API}/sessions/999/inbox").status_code == 401  # про чужие id не сообщаем

    # чтение без токена; сам токен снова не отдаётся и в БД лежит только хеш
    assert c.get(f"{API}/sessions/{a}").status_code == 200
    assert "token" not in c.get(f"{API}/sessions/{a}").json()
    assert c.get(f"{API}/topics").status_code == 200
    token = auth_a["Authorization"].split()[1]
    assert repo.get_token_hash(a) not in (None, token)

    topic = c.post(f"{API}/sessions/{a}/topics", json={"title": "t"}, headers=auth_a)
    assert topic.status_code == 201
    assert (
        c.post(f"{API}/sessions/{b}/topics", json={"title": "t"}, headers=auth_a).status_code == 401
    )
