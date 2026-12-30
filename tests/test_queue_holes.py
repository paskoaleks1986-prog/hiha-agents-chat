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
    assert message.pending(dba) == {} and message.wait_ready(dba) is None  # новостью не считается
    assert (
        message.inbox(dba).id == task
    )  # но остаётся за сессией: inbox вернёт, когда больше нечего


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


def test_an_answer_to_my_letter_is_read_once_and_holds_nothing(db) -> None:
    """Прочитав ответ, сессия не обязана писать в тему, чтобы получать почту дальше."""
    lead, dba, _ = _session("lead"), _session("dba"), _session("sec")
    topic = message.open_topic(lead, "t")
    question = message.send(lead, ["dba"], "вопрос", topic_id=topic)
    message.inbox(dba)
    answer = message.send(dba, ["lead"], "ответ", reply_to=question)
    assert message.wait_ready(lead) == {topic: 1}
    assert message.inbox(lead).id == answer
    assert message.inbox(lead) is None and message.pending(lead) == {}  # не повторяется
    other = message.open_topic(dba, "срочное")
    urgent = message.send(dba, ["lead"], "упал сервер", topic_id=other)
    assert message.wait_ready(lead) == {other: 1}  # и не глушит новую почту
    assert message.inbox(lead).id == urgent
    views = {v.id: v for v in message.history_views(topic_id=topic)}
    assert views[answer].waiting == frozenset()  # в мониторе ответа на ответ не ждём


def test_an_answer_to_a_colleague_of_my_role_is_delivered_once_too(db) -> None:
    """Спросившая сессия ушла: ответ берёт другая сессия роли и тоже не держит его."""
    lead, dba = _session("lead"), _session("dba")
    topic = message.open_topic(lead, "t")
    question = message.send(lead, ["dba"], "вопрос", topic_id=topic)
    message.inbox(dba)
    registry.unregister_session(lead)
    answer = message.send(dba, ["lead"], "ответ", reply_to=question)
    successor = _session("lead")
    assert message.inbox(successor).id == answer and message.inbox(successor) is None


def test_fyi_from_a_full_topic_reaches_the_listener(db, monkeypatch) -> None:
    """Тема набрала лимит: вопросы идут только открывшей роли, но письмо «к сведению»
    слушатель получает — отвечать на него не надо. Иначе стоп-хук считал его вечно, а inbox не отдавал."""
    from hiha_agent_chat.config import get_settings

    monkeypatch.setattr(get_settings().registry, "topic_message_limit", 3)
    lead, dba, obs = _session("lead"), _session("dba"), _session("obs")
    topic = message.open_topic(lead, "t")
    message.send(lead, ["dba"], "1", topic_id=topic)
    taken = message.inbox(dba)
    message.send(dba, ["lead"], "2", reply_to=taken.id)
    fyi = message.send(lead, [], "3: к сведению", topic_id=topic, listeners=["obs"])  # лимит
    message.resolve_topic(lead, topic, "итог", TopicStatus.RESOLVED)
    assert _stop_topics("obs") == [(topic, 1)]
    assert message.wait_ready(obs) == {topic: 1}
    assert message.inbox(obs).id == fyi
    assert message.inbox(obs) is None and _stop_topics("obs") == []
