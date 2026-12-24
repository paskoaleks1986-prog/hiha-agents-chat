"""Несколько сессий одной роли: в теме у роли один голос (topic_sessions_per_role)."""

import threading

import pytest
from fastapi.testclient import TestClient

from hiha_agent_chat import errors
from hiha_agent_chat.config import get_settings
from hiha_agent_chat.core import message, registry
from hiha_agent_chat.main import app
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn
from hiha_agent_chat.transports.mcp import server_mcp
from hiha_agent_chat.transports.mcp.broker import Broker


def _session(role: str) -> int:
    registry.register_agent(AgentIn(id=role, role=role))
    return registry.register_session(SessionIn(agent_id=role)).id


@pytest.fixture
def team(db):
    lead, a, b = _session("lead"), _session("dba"), _session("dba")
    topic = message.open_topic(lead, "t")
    first = message.send(lead, ["dba"], "первый", topic_id=topic)
    return lead, a, b, topic, first


def _per_role(monkeypatch, value: int) -> None:
    monkeypatch.setattr(get_settings().registry, "topic_sessions_per_role", value)


def test_second_session_neither_gets_letters_nor_speaks(team) -> None:
    lead, a, b, topic, first = team
    message.inbox(a)
    second = message.send(lead, ["dba"], "второй", topic_id=topic)
    assert message.inbox(b) is None and message.pending(b) == {}
    assert message.wait_ready(b) is None
    with pytest.raises(errors.TopicSeat, match=f"#{a}"):
        message.send(b, ["lead"], "встреваю", topic_id=topic)
    with pytest.raises(errors.TopicSeat):
        message.send(lead, [], "и тебе", topic_id=topic, to_sessions=[b])
    message.send(a, ["lead"], "ответ", reply_to=first)
    assert message.inbox(a).id == second  # всё идёт той же сессии


def test_other_topics_go_to_the_free_session(team) -> None:
    lead, a, b, _, first = team
    other = message.open_topic(lead, "u")
    mid = message.send(lead, ["dba"], "другая тема", topic_id=other)
    assert message.inbox(a).id == first
    assert message.inbox(b).id == mid


def test_seat_is_freed_when_the_session_leaves(team) -> None:
    _, a, b, _, first = team
    message.inbox(a)
    assert message.inbox(b) is None
    registry.unregister_session(a)
    assert message.inbox(b).id == first


def test_stuck_holder_is_taken_over_after_the_hold(team, monkeypatch) -> None:
    lead, a, b, _, first = team
    message.inbox(a)
    monkeypatch.setattr(get_settings().registry, "claim_hold_seconds", 0)
    assert message.inbox(b).id == first


def test_limit_is_configurable(team, monkeypatch) -> None:
    lead, a, b, topic, first = team
    message.inbox(a)
    second = message.send(lead, ["dba"], "второй", topic_id=topic)
    _per_role(monkeypatch, 2)
    assert message.inbox(b).id == second
    third = _session("dba")
    with pytest.raises(errors.TopicSeat):
        message.send(third, ["lead"], "третий", topic_id=topic)
    _per_role(monkeypatch, 0)
    assert message.send(third, ["lead"], "третий", topic_id=topic)


def test_listening_takes_no_seat(db) -> None:
    lead, a, b = _session("lead"), _session("dba"), _session("dba")
    topic = message.open_topic(lead, "t")
    message.send(lead, [], "к сведению", topic_id=topic, listeners=["dba"])
    message.inbox(a)
    assert message.send(b, ["lead"], "отвечаю я", topic_id=topic)


def test_two_sessions_cannot_take_one_seat_at_once(db) -> None:
    lead = _session("lead")
    workers = [_session("dba") for _ in range(8)]
    topic = message.open_topic(lead, "t")
    for n in range(8):
        message.send(lead, ["dba"], f"письмо {n}", topic_id=topic)
    got: dict[int, object] = {}
    threads = [
        threading.Thread(target=lambda s=s: got.update({s: message.inbox(s)})) for s in workers
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(v is not None for v in got.values()) == 1


def test_sender_is_told_that_colleagues_will_not_get_it(team) -> None:
    _, a, b, topic, _ = team
    message.inbox(a)
    mid = message.send(a, ["dba"], "коллеге", topic_id=topic)
    (delivery,) = message.delivery_status(mid)
    assert "represented in this topic by you" in delivery.warning
    assert message.inbox(b) is None


def test_api_and_mcp_say_who_holds_the_topic(team, monkeypatch) -> None:
    lead, a, _, topic, _ = team
    message.inbox(a)
    client = TestClient(app)
    monkeypatch.setattr(server_mcp, "broker", Broker("dba", client=client))
    with pytest.raises(Exception, match=f"handled by session #{a}"):
        server_mcp.send(["lead"], "я тоже", topic_id=topic)
    other = client.post("/api/v1/sessions", json={"agent_id": "dba"}).json()["id"]
    r = client.post(
        f"/api/v1/sessions/{other}/messages",
        json={"to": ["lead"], "text_msg": "x", "topic_id": topic},
    )
    assert r.status_code == 409 and r.json()["code"] == "topic_seat"
