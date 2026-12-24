from fastapi.testclient import TestClient

from hiha_agent_chat.db.init import check_db, drop_db
from hiha_agent_chat.main import app


def test_health_endpoint() -> None:
    response = TestClient(app).get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_startup_creates_empty_db() -> None:
    drop_db()  # совсем нет файла и папки с БД
    assert check_db()["exists"] is False

    with TestClient(app) as c:  # with запускает lifespan
        assert check_db()["missing_tables"] == []
        assert (
            c.post("/api/v1/agents", json={"id": "dev", "role": "r", "cwd": "/p"}).status_code
            == 201
        )
        assert c.post("/api/v1/sessions", json={"agent_id": "dev"}).status_code == 201
    drop_db()
