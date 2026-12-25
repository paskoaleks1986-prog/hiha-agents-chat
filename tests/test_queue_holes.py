"""Письмо не должно теряться молча: вопрос третьему, письма «к сведению» мимо занятой сессии."""

from hiha_agent_chat.adapters.claude_code import stop
from hiha_agent_chat.core import message, registry
from hiha_agent_chat.models import TopicStatus
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn


def _session(role: str) -> int:
    registry.register_agent(AgentIn(id=role, role=role))
    return registry.register_session(SessionIn(agent_id=role)).id


def _delegation():
    """lead просит dba, dba взял и в той же теме спросил sec."""
    lead, dba, sec = _session("lead"), _session("dba"), _session("sec")
    topic = message.open_topic(lead, "t")
    task = message.send(lead, ["dba"], "сделай", topic_id=topic)
    assert message.inbox(dba).id == task
    question = message.send(dba, ["sec"], "нужны данные", topic_id=topic)
    return lead, dba, sec, topic, task, question


def _stop_topics(role: str) -> list[tuple[int, int]]:
    context = message.agent_context(role).model_dump(mode="json")
    return [(t["id"], t["waiting"]) for t in stop.waiting_topics(context)]


def test_asking_a_third_role_keeps_the_task(db) -> None:
    _, dba, _, topic, task, _ = _delegation()
    assert message.pending(dba) == {topic: 1}  # долг виден
    assert message.wait_ready(dba) is None  # о своём отложенном не звоним
    assert message.inbox(dba).id == task  # и напоминаем, когда больше нечего


def test_answer_from_the_third_role_comes_before_the_deferred_task(db) -> None:
    lead, dba, sec, topic, task, question = _delegation()
    assert message.inbox(sec).id == question
    answer = message.send(sec, ["dba"], "вот", reply_to=question)
    assert message.wait_ready(dba) == {topic: 1}
    assert message.inbox(dba).id == answer
    message.send(dba, ["lead"], "готово", reply_to=task)
    assert message.inbox(dba) is None and message.pending(dba) == {}
    assert message.pending(lead) == {topic: 1}


def test_deferred_task_does_not_block_other_mail(db) -> None:
    lead, dba, _, _, task, _ = _delegation()
    other = message.open_topic(lead, "other")
    urgent = message.send(lead, ["dba"], "ещё", topic_id=other)
    assert message.inbox(dba).id == urgent
    message.send(dba, ["lead"], "ок", reply_to=urgent)
    assert message.inbox(dba).id == task


def test_message_to_the_asker_without_reply_to_answers(db) -> None:
    lead, dba, _ = _session("lead"), _session("dba"), _session("sec")
    topic = message.open_topic(lead, "t")
    message.send(lead, ["dba"], "сделай", topic_id=topic)
    message.inbox(dba)
    message.send(dba, ["lead"], "готово", topic_id=topic)
    assert message.inbox(dba) is None and message.pending(dba) == {}


def test_monitor_shows_the_deferred_task_as_awaiting(db) -> None:
    _, _, _, topic, task, _ = _delegation()
    views = {v.id: v for v in message.history_views(topic_id=topic)}
    assert views[task].waiting == {"dba"}


def test_stop_hook_reminds_about_fyi(db) -> None:
    lead, dba = _session("lead"), _session("dba")
    topic = message.open_topic(lead, "t")
    message.send(lead, [], "к сведению", topic_id=topic, listeners=["dba"])
    assert _stop_topics("dba") == [(topic, 1)]
    message.inbox(dba)
    assert _stop_topics("dba") == []


def test_fyi_survives_closing_the_topic(db) -> None:
    lead, dba = _session("lead"), _session("dba")
    topic = message.open_topic(lead, "t")
    fyi = message.send(lead, [], "к сведению", topic_id=topic, listeners=["dba"])
    message.resolve_topic(lead, topic, "итог", TopicStatus.RESOLVED)
    assert _stop_topics("dba") == [(topic, 1)]
    assert message.wait_ready(dba) == {topic: 1}
    assert message.inbox(dba).id == fyi
    assert message.inbox(dba) is None and _stop_topics("dba") == []  # сам итог не приходит
