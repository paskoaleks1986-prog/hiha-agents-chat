from datetime import timedelta

import pytest

from hiha_agent_chat.core import registry
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn


def test_two_sessions_heartbeat_unregister(db):
    registry.register_agent(AgentIn(id="dev", role="developer", cwd="/p"))
    a = registry.register_session(SessionIn(agent_id="dev", pid=1))
    b = registry.register_session(SessionIn(agent_id="dev", pid=2))  # второй инстанс того же агента
    assert {s.id for s in registry.list_online_sessions("dev")} == {a.id, b.id}

    assert registry.heartbeat(a.id).lease_expires_at >= a.lease_expires_at
    assert registry.unregister_session(a.id).status == "offline"
    assert [s.id for s in registry.list_online_sessions()] == [b.id]
    assert len(registry.list_sessions("dev")) == 2  # история не удаляется


def test_expired_lease_means_offline(db, monkeypatch):
    registry.register_agent(AgentIn(id="dev", role="developer", cwd="/p"))
    s = registry.register_session(SessionIn(agent_id="dev"))
    later = s.lease_expires_at + timedelta(seconds=1)
    monkeypatch.setattr(registry, "_now", lambda: later)

    assert registry.list_online_sessions() == []  # offline уже до expire_sessions
    with pytest.raises(registry.SessionExpired):
        registry.heartbeat(s.id)
    assert registry.expire_sessions() == 1
    assert registry.expire_sessions() == 0
    done = registry.get_session(s.id)
    assert done.status == "offline" and done.ended_at == s.lease_expires_at
