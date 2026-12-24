from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest

from hiha_agent_chat import errors
from hiha_agent_chat.config import get_settings
from hiha_agent_chat.core import message, registry
from hiha_agent_chat.models import TopicPriority, TopicStatus
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn
from hiha_agent_chat.storage.repositories import chat


def _session(role: str) -> int:
    registry.register_agent(AgentIn(id=role, role=role))
    return registry.register_session(SessionIn(agent_id=role)).id


def test_lease_follows_activity_and_never_shrinks(db) -> None:
    dev, tester = _session("dev"), _session("tester")
    topic = message.open_topic(dev, "задачи")
    message.send(dev, ["tester"], "задача", topic_id=topic)
    cfg = get_settings().registry

    before = registry.get_session(tester).lease_expires_at
    assert message.inbox(tester).text_msg == "задача"
    held = registry.get_session(tester).lease_expires_at
    # письмо у сессии: lease не короче claim_hold
    assert held - datetime.now(UTC) > timedelta(seconds=cfg.claim_hold_seconds - 60)
    assert held > before

    message.pending(tester)  # короткий вызов не сокращает срок удержания
    assert registry.get_session(tester).lease_expires_at == held


def test_dead_session_cannot_act(db) -> None:
    dev = _session("dev")
    topic = message.open_topic(dev, "t")
    registry.unregister_session(dev)
    for call in (
        lambda: message.send(dev, ["dev"], "x", topic_id=topic),
        lambda: message.inbox(dev),
        lambda: message.open_topic(dev, "ещё"),
    ):
        with pytest.raises(errors.SessionExpired):
            call()


def test_only_opener_role_changes_topic_status(db) -> None:
    dev1, dev2, tester = _session("dev"), _session("dev"), _session("tester")
    topic = message.open_topic(dev1, "t")

    with pytest.raises(errors.Forbidden):
        message.set_topic_status(tester, topic, TopicStatus.CLOSED)
    message.set_topic_status(dev2, topic, TopicStatus.RESOLVED)  # другой инстанс той же роли


def test_claim_hold_cap_lets_another_session_take_over(db) -> None:
    dev, t1, t2 = _session("dev"), _session("tester"), _session("tester")
    topic = message.open_topic(dev, "t")
    first = message.send(dev, ["tester"], "долго держат", topic_id=topic)

    assert chat.inbox(t1).id == first
    assert chat.inbox(t2) is None  # t1 жива и держит письмо
    assert chat.inbox(t2, hold=timedelta(0)).id == first  # срок удержания вышел


def test_settings_validation() -> None:
    from hiha_agent_chat.config.schema import RegistrySettings

    with pytest.raises(ValueError):
        RegistrySettings(session_lease_seconds=600, claim_hold_seconds=300)


def test_super_topics_first_but_started_work_is_not_dropped(db, monkeypatch) -> None:
    monkeypatch.setattr(get_settings().registry, "topic_sessions_per_role", 0)  # две сессии роли
    dev, t1, t2 = _session("dev"), _session("tester"), _session("tester")
    plain = message.open_topic(dev, "обычная")
    urgent = message.open_topic(dev, "срочная", TopicPriority.SUPER)
    p1 = message.send(dev, ["tester"], "обычная 1", topic_id=plain)
    p2 = message.send(dev, ["tester"], "обычная 2", topic_id=plain)
    s1 = message.send(dev, ["tester"], "срочная", topic_id=urgent)

    assert message.inbox(t1).id == s1  # super раньше, хотя письмо новее
    assert message.inbox(t2).id == p1  # дальше обычная очередь FIFO
    message.send(t1, ["dev"], "готово", reply_to=s1)
    assert message.inbox(t1).id == p2

    message.set_topic_priority(dev, plain, TopicPriority.SUPER)  # приоритет можно поменять
    with pytest.raises(errors.Forbidden):
        message.set_topic_priority(t1, plain, TopicPriority.NORMAL)

    # свои письма не вытесняются: t2 держит p1, новая super-тема его не отменяет
    urgent2 = message.open_topic(dev, "ещё срочная", TopicPriority.SUPER)
    message.send(dev, ["tester"], "срочная 2", topic_id=urgent2)
    assert message.inbox(t2).id == p1


def test_assign_task_to_session(db) -> None:
    dev, t1, t2, rev = _session("dev"), _session("tester"), _session("tester"), _session("reviewer")
    topic = message.open_topic(dev, "t")

    task = message.send(dev, [], "тебе лично", topic_id=topic, to_sessions=[t2])
    assert message.pending(t1) == {}  # другая сессия роли письма не видит
    assert message.inbox(t1) is None
    got = message.inbox(t2)
    assert got.id == task and got.recipients[0].session_id == t2

    for bad in (
        dict(to=["tester"], to_sessions=[t1]),  # одна роль дважды
        dict(to=[], to_sessions=[t1, t2]),  # две сессии одной роли
    ):
        with pytest.raises(errors.Invalid):
            message.send(dev, topic_id=topic, text_msg="x", **bad)
    registry.unregister_session(rev)
    with pytest.raises(errors.SessionExpired):  # назначить можно только живую сессию
        message.send(dev, [], "x", topic_id=topic, to_sessions=[rev])


def test_expired_claim_is_not_returned_to_its_previous_owner(db) -> None:
    dev, a, b = _session("dev"), _session("tester"), _session("tester")
    topic = message.open_topic(dev, "t")
    mid = message.send(dev, ["tester"], "долго держат", topic_id=topic)
    expired = timedelta(0)  # срок удержания вышел сразу

    assert chat.inbox(a).id == mid  # A взяла письмо
    # A жива, но держит письмо дольше срока: как своё оно ей больше не отдаётся
    assert chat.inbox(a, hold=expired) is None
    assert chat.holds_claim(a, hold=expired) is False  # и занятой её не считаем
    assert chat.pending(a, hold=expired) == {}

    assert chat.inbox(b, hold=expired).id == mid  # перехватила другая сессия роли
    assert chat.inbox(a) is None  # A с B за письмо не конкурирует
    assert chat.inbox(b).id == mid  # у B оно теперь своё (свежий срок удержания)


def test_reply_does_not_close_assigned_tasks_not_yet_received(db) -> None:
    pm, dev = _session("pm"), _session("dev")
    topic = message.open_topic(pm, "t")
    a = message.send(pm, [], "задача A", topic_id=topic, to_sessions=[dev])
    b = message.send(pm, [], "задача B", topic_id=topic, to_sessions=[dev])

    assert message.inbox(dev).id == a
    message.send(dev, ["pm"], "A готова", reply_to=a)
    assert message.pending(dev) == {topic: 1}
    got = message.inbox(dev)
    assert got.id == b and got.recipients[0].read_at is not None


def test_started_task_goes_before_a_more_urgent_assigned_one(db) -> None:
    pm, dev = _session("pm"), _session("dev")
    plain = message.open_topic(pm, "обычная")
    urgent = message.open_topic(pm, "срочная", TopicPriority.SUPER)
    started = message.send(pm, ["dev"], "начатая", topic_id=plain)
    assert message.inbox(dev).id == started

    message.send(pm, [], "срочная", topic_id=urgent, to_sessions=[dev])
    assert message.inbox(dev).id == started


def test_assigned_task_is_announced_and_hold_starts_on_receipt(db) -> None:
    pm, dev, other = _session("pm"), _session("dev"), _session("dev")
    topic = message.open_topic(pm, "t")
    task = message.send(pm, [], "задача", topic_id=topic, to_sessions=[dev])

    assert chat.get_message(task).recipients[0].read_at is None  # назначено, но ещё не получено
    assert message.wait_ready(dev) == {topic: 1}  # wait и callback о задаче сообщают
    assert chat.inbox(other, hold=timedelta(0)) is None  # срок удержания ещё не идёт
    assert chat.inbox(dev).id == task
    assert message.wait_ready(dev) is None  # получил — занят


def test_assigned_task_returns_to_the_role_if_the_session_leaves(db) -> None:
    pm, dev, other = _session("pm"), _session("dev"), _session("dev")
    topic = message.open_topic(pm, "t")
    task = message.send(pm, [], "задача", topic_id=topic, to_sessions=[dev])

    registry.unregister_session(dev)
    assert message.inbox(other).id == task


def test_concurrent_inbox_never_gives_one_message_twice(db) -> None:
    dev = _session("dev")
    testers = [_session("tester") for _ in range(6)]
    topic = message.open_topic(dev, "t")
    sent = {message.send(dev, ["tester"], f"письмо {n}", topic_id=topic) for n in range(6)}
    barrier = Barrier(len(testers))

    def take(session_id: int) -> int | None:
        barrier.wait()
        got = chat.inbox(session_id)
        return got and got.id

    with ThreadPoolExecutor(max_workers=len(testers)) as pool:
        taken = [m for m in pool.map(take, testers) if m is not None]
    assert len(taken) == len(set(taken)) and set(taken) <= sent
    for session_id in testers:  # проигравшие гонку добирают остаток
        chat.inbox(session_id)
    assert {chat.inbox(s).id for s in testers} == sent


def test_full_topic_breaks_the_loop_and_holds_nobody(db, monkeypatch) -> None:
    monkeypatch.setattr(get_settings().registry, "topic_message_limit", 4)
    a, b = _session("alice"), _session("bob")
    topic = message.open_topic(a, "курилка")
    other = message.open_topic(a, "работа")

    message.send(a, ["bob"], "1", topic_id=topic)
    for sender, receiver, role in ((b, a, "alice"), (a, b, "bob")):  # письма 2 и 3
        taken = message.inbox(sender)
        message.send(sender, [role], "спасибо", reply_to=taken.id)
    taken = message.inbox(b)
    last = message.send(b, ["alice"], "и тебе", reply_to=taken.id)  # письмо 4: лимит

    assert "limit of 4" in message.delivery_status(last)[0].warning
    assert message.delivery_status(last)[0].online_sessions == 1
    # открывшая роль видит последний ответ, иначе ждала бы его впустую; остальные свободны
    assert message.wait_ready(a) == {topic: 1} and message.inbox(a).id == last
    assert message.wait_ready(b) is None and chat.holds_claim(b, limit=4) is False
    with pytest.raises(errors.TopicLimit):
        message.send(b, ["alice"], "ещё", topic_id=topic)
    unread = message.send(a, ["bob"], "итог", topic_id=topic)  # открывшая роль завершает
    assert message.delivery_status(unread)[0].online_sessions == 0
    assert message.inbox(b) is None and message.pending(b) == {}
    assert message.inbox(a) is None  # ответила — свободна
    message.set_topic_status(a, topic, TopicStatus.RESOLVED)

    task = message.send(a, ["bob"], "дело", topic_id=other)  # другие темы не задеты
    assert message.inbox(b).id == task


def test_zero_limit_means_no_limit(db, monkeypatch) -> None:
    monkeypatch.setattr(get_settings().registry, "topic_message_limit", 0)
    a, b = _session("alice"), _session("bob")
    topic = message.open_topic(a, "t")
    for n in range(25):
        message.send(b, ["alice"], str(n), topic_id=topic)
    assert message.pending(a) == {topic: 25}
