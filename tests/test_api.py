from fastapi.testclient import TestClient

from hiha_agent_chat.main import app


def test_registry_api(db) -> None:
    c = TestClient(app)
    agent = {"id": "dev", "role": "developer"}

    assert c.post("/api/v1/agents", json=agent).status_code == 201
    assert c.post("/api/v1/agents", json=agent).status_code == 200  # уже есть: обновлён
    assert c.get("/api/v1/agents/dev").json()["role"] == "developer"
    assert c.get("/api/v1/agents/nope").status_code == 404
    assert c.post("/api/v1/sessions", json={"agent_id": "nope"}).status_code == 404
    assert c.post("/api/v1/agents", json={"id": "x"}).status_code == 422

    r = c.post("/api/v1/sessions", json={"agent_id": "dev", "pid": 7})
    assert r.status_code == 201 and r.json()["status"] == "online"
    sid = r.json()["id"]
    c.post("/api/v1/sessions", json={"agent_id": "dev"})  # второй инстанс
    assert len(c.get("/api/v1/sessions", params={"online": True}).json()) == 2

    assert c.post(f"/api/v1/sessions/{sid}/heartbeat").status_code == 200
    r = c.delete(f"/api/v1/sessions/{sid}")
    assert r.json()["status"] == "offline"
    assert c.post(f"/api/v1/sessions/{sid}/heartbeat").status_code == 409
    assert c.get("/api/v1/sessions/999").status_code == 404
    assert len(c.get("/api/v1/sessions", params={"agent_id": "dev"}).json()) == 2  # история
