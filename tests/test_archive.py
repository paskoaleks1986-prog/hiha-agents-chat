import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from hiha_agent_chat import errors
from hiha_agent_chat.config import get_settings
from hiha_agent_chat.core import archive, message, registry
from hiha_agent_chat.main import app
from hiha_agent_chat.models import TopicStatus
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn
from hiha_agent_chat.storage.repositories import archive as repo


@pytest.fixture(autouse=True)
def _folder(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings().storage, "archive_dir", tmp_path / "archive")


def _session(role: str) -> int:
    registry.register_agent(AgentIn(id=role, role=role))
    return registry.register_session(SessionIn(agent_id=role)).id


def _topic(session: int, to: str, status: TopicStatus | None = None, letters: int = 2) -> int:
    topic = message.open_topic(session, "t")
    previous = None
    for n in range(letters):
        kwargs = {"reply_to": previous} if previous else {"topic_id": topic}
        previous = message.send(session, [to], f"тема {topic} письмо {n}", links=["u"], **kwargs)
    if status:
        message.set_topic_status(session, topic, status)
    return topic


def test_only_finished_topics_leave_and_numbers_are_not_reused(db, monkeypatch) -> None:
    monkeypatch.setattr(get_settings().registry, "topic_sessions_per_role", 0)  # две сессии роли
    gone, lead = _session("old"), _session("lead")
    done = _topic(gone, "lead", TopicStatus.RESOLVED)
    live = _topic(lead, "lead")
    closed = _topic(lead, "lead", TopicStatus.CLOSED)  # самые большие номера уезжают в архив
    registry.unregister_session(gone)

    result = archive.run()

    assert (result.topics, result.messages, result.sessions) == (2, 4, 1)
    assert [t.id for t in message.list_topics()] == [live]
    assert {m.topic_id for m in message.history(None)} == {live}
    # очередь не задета: письма темы получает другая сессия роли (своих сессия не получает)
    assert message.inbox(_session("lead")).topic_id == live
    new = message.open_topic(lead, "новая")
    assert new > closed > done
    assert message.send(lead, ["lead"], "x", topic_id=new) > 6
    assert archive.run() is None  # больше нечего


def test_topic_changed_during_archiving_stays(db) -> None:
    lead = _session("lead")
    reopened = _topic(lead, "lead", TopicStatus.RESOLVED)
    appended = _topic(lead, "lead", TopicStatus.RESOLVED)
    ids, last_message, last_session = repo.marks()  # копия сделана в этот момент
    message.set_topic_status(lead, reopened, TopicStatus.OPEN)
    message.set_topic_status(lead, appended, TopicStatus.OPEN)
    message.send(lead, ["lead"], "дописали", topic_id=appended)
    message.set_topic_status(lead, appended, TopicStatus.RESOLVED)

    removed = repo.purge(ids, last_message, last_session, _later())
    assert removed[:2] == ([], 0)
    assert len(message.list_topics()) == 2


def _later():
    from hiha_agent_chat.clock import utcnow

    return utcnow()


def test_archive_at_start_only_when_full(db, monkeypatch) -> None:
    lead = _session("lead")
    _topic(lead, "lead", TopicStatus.CLOSED, letters=3)
    storage = get_settings().storage

    monkeypatch.setattr(storage, "archive_after_messages", 0)
    assert archive.run_if_full() is None and archive.status().percent is None
    monkeypatch.setattr(storage, "archive_after_messages", 10)
    assert archive.run_if_full() is None and archive.status().percent == 30
    monkeypatch.setattr(storage, "archive_after_messages", 3)
    assert archive.run_if_full().messages == 3


def test_operator_closes_any_topic(db) -> None:
    lead = _session("lead")
    topic = _topic(lead, "lead")
    message.close_topic(topic)
    assert message.get_topic(topic).status == "closed"
    message.close_topic(topic)  # повтор безопасен
    with pytest.raises(errors.NotFound):
        message.close_topic(999)


def test_archive_is_readable_and_read_only(db) -> None:
    lead = _session("lead")
    done = _topic(lead, "lead", TopicStatus.RESOLVED)
    live = _topic(lead, "lead")
    name = archive.run().path.name

    assert [a.name for a in archive.list_archives()] == [name]
    assert {t.id for t in message.list_topics(name)} == {done, live}
    old = message.history(None, name, topic_id=done)
    assert len(old) == 2 and old[0].attachments and old[0].recipients
    assert message.token_stats(name).messages == 4
    assert message.history(None, name[:-3], topic_id=done)  # имя можно без .db
    assert message.history(None, topic_id=done) == []  # в рабочей её нет

    with pytest.raises(Exception, match="readonly"):
        with archive.sessions_of(name).begin() as session:
            session.execute(text("delete from messages"))
    for bad in ("../test.db", "/etc/passwd", "nope"):
        with pytest.raises(errors.NotFound):
            message.history(1, bad)


def test_archives_of_a_neighbour_database_are_not_listed(db) -> None:
    lead = _session("lead")
    _topic(lead, "lead", TopicStatus.CLOSED)
    name = archive.run().path.name
    folder = get_settings().storage.resolved_archive_dir
    for other in ("demo-20260101-000000.db", "test-copy-20260101-000000.db", "notes.db"):
        (folder / other).write_bytes(b"")
    assert [a.name for a in archive.list_archives()] == [name]


def test_server_start_archives_a_full_database(db, monkeypatch, capsys) -> None:
    lead = _session("lead")
    done = _topic(lead, "lead", TopicStatus.CLOSED)
    live = _topic(lead, "lead")
    monkeypatch.setattr(get_settings().storage, "archive_after_messages", 4)
    with TestClient(app) as client:  # запуск lifespan
        assert [t["id"] for t in client.get("/api/v1/topics").json()] == [live]
        name = client.get("/api/v1/archives").json()[0]["name"]
        old = client.get("/api/v1/topics", params={"archive": name}).json()
        assert {t["id"] for t in old} == {done, live}
        found = client.get("/api/v1/messages", params={"archive": name, "topic_id": done}).json()
        assert len(found) == 2
        stats = client.get("/api/v1/messages/tokens", params={"archive": name}).json()
        assert stats["messages"] == 4
        assert client.get("/api/v1/topics", params={"archive": "../x"}).status_code == 404
    out = capsys.readouterr().out
    assert "Archived 1 topics, 2 messages" in out and "close the ones" in out


def test_server_starts_even_if_archiving_fails(db, monkeypatch, capsys) -> None:
    def broken():
        raise OSError("disk full")

    monkeypatch.setattr(archive, "run_if_full", broken)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
    assert "Archiving failed" in capsys.readouterr().out


def test_failed_copy_removes_nothing_and_leaves_no_file(db, monkeypatch) -> None:
    lead = _session("lead")
    _topic(lead, "lead", TopicStatus.CLOSED)
    monkeypatch.setattr(repo, "counts", lambda: (10**6, 0, 0))  # копия «неполная»
    with pytest.raises(errors.StorageError):
        archive.run()
    assert list(get_settings().storage.resolved_archive_dir.iterdir()) == []
    assert len(message.history(None)) == 2


def test_stale_unfinished_copies_are_removed(db) -> None:
    lead = _session("lead")
    _topic(lead, "lead", TopicStatus.CLOSED)
    folder = get_settings().storage.resolved_archive_dir
    folder.mkdir(parents=True)
    stale, fresh = folder / "test-20260101-000000.db.part", folder / "test-20260102-000000.db.part"
    stale.write_bytes(b"x")
    fresh.write_bytes(b"x")
    os.utime(stale, (0, 0))
    archive.run()
    assert not stale.exists() and fresh.exists()


def test_unusable_archive_folder_is_a_readable_error(db, tmp_path, monkeypatch) -> None:
    lead = _session("lead")
    _topic(lead, "lead", TopicStatus.CLOSED)
    blocker = tmp_path / "busy"
    blocker.write_text("")
    monkeypatch.setattr(get_settings().storage, "archive_dir", blocker)
    with pytest.raises(errors.StorageError, match="Cannot create the archive folder"):
        archive.run()
    assert len(message.history(None)) == 2
