"""Вывод команд db status, db archive и db topic."""

from hiha_agent_chat.core import archive, message

SHOWN = 20  # сколько тем называем поимённо


def _names(rows: list, total: int) -> None:
    for topic_id, title in rows[:SHOWN]:
        print(f"  #{topic_id}  {title}")
    if total > SHOWN:
        print(f"  … и ещё {total - SHOWN}")


def close_topics(topic_ids: list[int]) -> None:
    for topic_id in topic_ids:
        message.close_topic(topic_id)
        print(f"Тема #{topic_id} закрыта, уедет при следующей архивации")


def _fill(state: archive.Status) -> str:
    if state.percent is None:
        return f"Писем: {state.messages} (порог архивации выключен)"
    return f"Писем: {state.messages} из {state.limit} ({state.percent}%)"


def _advise(state: archive.Status) -> None:
    if state.crowded:
        print("Открытые темы занимают больше половины порога: закройте лишние (db topic close N).")


def list_files() -> None:
    rows = archive.list_archives()
    for a in rows:
        print(f"{a.name}  {a.size / 1e6:.1f} МБ")
    if not rows:
        print("Архивов нет")


def show_status() -> None:
    state = archive.status()
    print(_fill(state))
    print(f"В завершённых темах: {state.finished_messages} писем, тем: {state.finished_topics}")
    if state.finished_topics:
        print("Уедут в архив (db archive):")
        rows = [(i, title) for i, title, _ in archive.finished_topics(SHOWN)]
        _names(rows, state.finished_topics)
    _advise(state)


def archive_now() -> None:
    result = archive.run()
    state = archive.status()
    if result is None:
        print(f"Нечего архивировать: завершённых тем нет. {_fill(state)}")
    else:
        print(f"Архив: {result.path}")
        print(f"Перенесено тем: {result.topics}, писем: {result.messages}")
        _names(result.removed, result.topics)
        print(f"Убрано старых сессий: {result.sessions}. {_fill(state)}")
        if not result.compacted:
            print("Файл не сжат: база занята. Место освободится при следующей архивации.")
    _advise(state)
