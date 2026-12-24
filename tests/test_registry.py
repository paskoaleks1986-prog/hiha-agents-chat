from datetime import UTC, datetime, timedelta

import pytest

from hiha_agent_chat.core import registry
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn, SessionRead


def test_two_sessions_heartbeat_unregister(db):
    registry.register_agent(AgentIn(id="dev", role="developer"))
    a = registry.register_session(SessionIn(agent_id="dev", pid=1))
    b = registry.register_session(SessionIn(agent_id="dev", pid=2))  # второй инстанс того же агента
    assert {s.id for s in registry.list_online_sessions("dev")} == {a.id, b.id}

    assert registry.heartbeat(a.id).lease_expires_at >= a.lease_expires_at
    assert registry.unregister_session(a.id).status == "offline"
    assert [s.id for s in registry.list_online_sessions()] == [b.id]
    assert len(registry.list_sessions("dev")) == 2  # история не удаляется


def test_expired_lease_means_offline(db, monkeypatch):
    registry.register_agent(AgentIn(id="dev", role="developer"))
    s = registry.register_session(SessionIn(agent_id="dev"))
    later = s.lease_expires_at + timedelta(seconds=1)
    monkeypatch.setattr(registry, "_now", lambda: later.replace(tzinfo=None))

    assert registry.list_online_sessions() == []  # offline уже до expire_sessions
    with pytest.raises(registry.SessionExpired):
        registry.heartbeat(s.id)
    assert registry.expire_sessions() == 1
    assert registry.expire_sessions() == 0
    done = registry.get_session(s.id)
    assert done.status == "offline" and done.ended_at == s.lease_expires_at


def test_status_is_effective():
    past = datetime.now(UTC) - timedelta(seconds=5)
    stale = SessionRead(
        id=1,
        agent_id="dev",
        runtime_session_id=None,
        cwd=None,
        callback_url=None,
        pid=None,
        started_at=past,
        last_activity_at=past,
        lease_expires_at=past,
        ended_at=None,
    )  # в БД ещё online, lease уже истёк
    assert stale.status == "offline"
    assert stale.model_dump(mode="json")["lease_expires_at"].endswith("Z")  # в JSON время с UTC


def test_scheduler_closes_expired_sessions(db) -> None:
    import asyncio

    from hiha_agent_chat.clock import utcnow
    from hiha_agent_chat.storage.repositories import registry as repo
    from hiha_agent_chat.workers import session_scheduler

    registry.register_agent(AgentIn(id="dev", role="developer"))
    now = utcnow()
    dead = repo.add_session(SessionIn(agent_id="dev"), now, now - timedelta(seconds=1))
    alive = registry.register_session(SessionIn(agent_id="dev"))

    async def run_briefly():
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(session_scheduler.run(0.01), timeout=0.3)

    asyncio.run(run_briefly())
    assert registry.get_session(dead.id).ended_at is not None  # закрыта фоном
    assert registry.get_session(alive.id).ended_at is None
