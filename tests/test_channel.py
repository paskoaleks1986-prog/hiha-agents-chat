"""Канал Claude Code: когда цикл ring() шлёт уведомление о новой почте.

Без Claude и без процесса: ring() крутится напрямую, уведомления читаются из канала памяти.
Брокер в большинстве тестов поддельный и отдаёт заранее заданные состояния очереди по шагам;
после последнего шага цикл отменяется, поэтому тесты не зависят от времени.
"""

import re

import anyio
import pytest

from hiha_agent_chat.transports.mcp import server_mcp
from hiha_agent_chat.transports.mcp.claude import channel


@pytest.fixture(autouse=True)
def no_pauses(monkeypatch):
    monkeypatch.setattr(channel, "REPEAT_SECONDS", 0)
    monkeypatch.setattr(channel, "RETRY_SECONDS", 0)


def _state(topic_id: int = 1, count: int = 1, **extra) -> dict:
    return {"topic_id": topic_id, "count": count, "full": False, **extra}


class Script:
    """Брокер по сценарию: каждый wait() — следующий шаг (состояние, исключение или функция)."""

    def __init__(self, steps, scope):
        self.steps, self.scope, self.calls = list(steps), scope, 0

    def wait(self):
        self.calls += 1
        if not self.steps:  # сценарий кончился: останавливаем цикл (мы в рабочем потоке)
            anyio.from_thread.run_sync(self.scope.cancel)
            return None
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step() if callable(step) else step

    def topics(self):
        raise AssertionError("the channel must not read topic titles")


def _sent(receive) -> list:
    messages = []
    while True:
        try:
            messages.append(receive.receive_nowait().message)
        except anyio.WouldBlock:
            return messages


def _ring(monkeypatch, steps) -> list:
    """Прогоняет ring() по сценарию и возвращает отправленные уведомления."""

    async def main():
        send, receive = anyio.create_memory_object_stream(100)
        monkeypatch.setattr(channel, "ready", anyio.Event())
        channel.ready.set()
        with anyio.fail_after(10):  # зависший цикл — это провал теста, а не вечное ожидание
            with anyio.CancelScope() as scope:
                broker = Script(steps, scope)
                monkeypatch.setattr(server_mcp, "_broker", lambda: broker)
                await channel.ring(send)
        return _sent(receive)

    return anyio.run(main)


def test_nothing_is_sent_until_the_client_listed_the_tools(monkeypatch) -> None:
    async def main():
        send, receive = anyio.create_memory_object_stream(100)
        monkeypatch.setattr(channel, "ready", anyio.Event())
        with anyio.fail_after(10):
            with anyio.CancelScope() as scope:
                broker = Script([[_state()]], scope)
                monkeypatch.setattr(server_mcp, "_broker", lambda: broker)
                async with anyio.create_task_group() as tg:
                    tg.start_soon(channel.ring, send)
                    await anyio.wait_all_tasks_blocked()
                    assert broker.calls == 0 and _sent(receive) == []
                    channel.ready.set()
        assert len(_sent(receive)) == 1

    anyio.run(main)


def test_an_unchanged_queue_is_announced_once(monkeypatch) -> None:
    assert len(_ring(monkeypatch, [[_state()], [_state()], [_state()]])) == 1


def test_a_grown_queue_is_announced_again(monkeypatch) -> None:
    assert len(_ring(monkeypatch, [[_state(count=1)], [_state(count=2)]])) == 2


def test_a_queue_that_emptied_and_filled_is_announced_again(monkeypatch) -> None:
    assert len(_ring(monkeypatch, [[_state()], None, [_state()]])) == 2


def test_a_second_topic_is_announced_with_both(monkeypatch) -> None:
    sent = _ring(monkeypatch, [[_state(1)], [_state(1), _state(2)]])
    assert len(sent) == 2
    assert sent[1].params["content"] == "New mail: 2 messages in topics #1, #2. Call inbox."


def test_any_change_of_the_queue_state_rings(monkeypatch) -> None:
    """Сравнивается состояние целиком: то же число, но другое содержимое — это новость."""
    steps = [[_state(last_message_id=1)], [_state(last_message_id=2)]]
    assert len(_ring(monkeypatch, steps)) == 2


def test_a_broker_failure_does_not_stop_the_channel(monkeypatch, capsys) -> None:
    sent = _ring(monkeypatch, [[_state(count=1)], RuntimeError("boom"), [_state(count=2)]])
    assert [m.params["meta"]["letters"] for m in sent] == ["1", "2"]
    assert "hiha-agent-chat channel: boom" in capsys.readouterr().err


def test_the_notification_has_the_claude_channel_shape(monkeypatch) -> None:
    pending = [_state(count=2)]
    (sent,) = _ring(monkeypatch, [pending])
    assert sent.method == "notifications/claude/channel"
    assert sent.params == {
        "content": channel.new_mail_text(pending),
        "meta": channel.new_mail_meta(pending),
    }
    # ключ не из букв, цифр и подчёркивания Claude Code молча отбрасывает
    for key, value in sent.params["meta"].items():
        assert re.fullmatch(r"[A-Za-z0-9_]+", key) and isinstance(value, str)


def test_text_names_topic_numbers_and_never_titles() -> None:
    """Название темы пишет другой агент, а событие канала модель читает как просьбу пользователя."""
    assert channel.new_mail_text([_state(3, 1)]) == "New mail: 1 message in topic #3. Call inbox."
    assert channel.new_mail_text([_state(3, 2), _state(5, 1)]) == (
        "New mail: 3 messages in topics #3, #5. Call inbox."
    )


def test_many_topics_are_cut_newest_first() -> None:
    pending = [_state(i, 2, last_message_id=i * 10) for i in range(1, 9)]
    assert channel.new_mail_text(pending) == (
        "New mail: 16 messages in topics #8, #7, #6, #5, #4 and 3 more. Call inbox."
    )
    assert channel.new_mail_meta(pending) == {"letters": "16", "topic_ids": "8,7,6,5,4"}


def _delays(monkeypatch, steps) -> list:
    """Паузы цикла после каждого шага сценария."""
    seen: list[float] = []
    real_sleep = anyio.sleep

    async def record(seconds):
        seen.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(channel, "REPEAT_SECONDS", 2)
    monkeypatch.setattr(channel.anyio, "sleep", record)
    _ring(monkeypatch, steps)
    return seen[: len(steps)]


def test_polling_slows_down_while_the_same_letters_wait(monkeypatch) -> None:
    assert _delays(monkeypatch, [[_state()]] * 6) == [2, 4, 8, 10, 10, 10]


def test_any_news_brings_the_fast_polling_back(monkeypatch) -> None:
    steps = [[_state()], [_state()], [_state(count=2)], [_state(count=2)]]
    assert _delays(monkeypatch, steps) == [2, 4, 2, 4]


def test_an_empty_queue_never_slows_the_channel_down(monkeypatch) -> None:
    """Пустой ответ long-poll — не «всё по-прежнему»: следующее письмо не должно ждать паузу."""
    assert _delays(monkeypatch, [None, None, None, [_state()], None, None]) == [2] * 6


def test_channel_meta_has_only_strings() -> None:
    meta = channel.new_mail_meta([{"topic_id": 3, "count": 2}, {"topic_id": 5, "count": 1}])
    assert meta == {"letters": "3", "topic_ids": "3,5"}


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_wait_returns_what_the_channel_announces(agents) -> None:
    tester = agents("tester")
    assert tester.wait(timeout=1) is None
    agents("dev")
    server_mcp.send(to=["tester"], text="ждёт", topic="t")
    assert tester.wait(timeout=5) == [
        {"topic_id": 1, "count": 1, "last_message_id": 1, "full": False}
    ]


def test_a_new_letter_behind_the_same_count_is_announced(agents, monkeypatch, capsys) -> None:
    """D1: сессия держит письмо 1, приходит письмо 2 в ту же тему, сессия отвечает на первое.

    Канал всё это время ждал в long-poll и пустой очереди не видел: для него снова «тема: 1».
    Брокер настоящий: дефект в том, что он отдаёт одинаковое состояние для разных писем.
    """
    dev, tester = agents("dev"), agents("tester")
    tester.connect()
    topic = dev.open_topic("t")["id"]
    seen: list[list[dict]] = []

    def first_letter():
        dev.send(to=["tester"], text_msg="one", topic_id=topic)
        seen.append(tester.wait(timeout=1))
        return seen[-1]

    def second_letter_behind_the_first():
        letter = tester.inbox()
        dev.send(to=["tester"], text_msg="two", topic_id=topic)
        tester.send(to=["dev"], text_msg="reply", reply_to=letter["id"])
        seen.append(tester.wait(timeout=1))
        return seen[-1]

    sent = _ring(monkeypatch, [first_letter, second_letter_behind_the_first])
    # ring() глотает исключения шагов, поэтому предпосылки проверяем здесь и не через assert:
    # сломанный сценарий не должен сойти за ожидаемый провал D1
    counts = [[p["count"] for p in state or []] for state in seen]
    if counts != [[1], [1]] or capsys.readouterr().err:
        pytest.fail(f"the scenario itself is broken: queue states {seen}")
    assert len(sent) == 2
