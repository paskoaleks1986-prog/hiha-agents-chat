"""Вывод команд db status, db archive и db topic."""

from hiha_agent_chat.core import archive, message

SHOWN = 20  # сколько тем называем поимённо


def _names(rows: list, total: int) -> None:
    for topic_id, title in rows[:SHOWN]:
        print(f"  #{topic_id}  {title}")
    if total > SHOWN:
        print(f"  … and {total - SHOWN} more")


def close_topics(topic_ids: list[int]) -> None:
    for topic_id in topic_ids:
        message.close_topic(topic_id)
        print(f"Topic #{topic_id} closed, it will be archived on the next run")


def _fill(state: archive.Status) -> str:
    if state.percent is None:
        return f"Messages: {state.messages} (archive threshold is off)"
    return f"Messages: {state.messages} of {state.limit} ({state.percent}%)"


def _advise(state: archive.Status) -> None:
    if state.crowded:
        print(
            "Open topics take more than half of the threshold: close the stale ones (db topic close N)."
        )


def list_files() -> None:
    rows = archive.list_archives()
    for a in rows:
        print(f"{a.name}  {a.size / 1e6:.1f} MB")
    if not rows:
        print("No archives")


def show_status() -> None:
    state = archive.status()
    print(_fill(state))
    print(
        f"In finished topics: {state.finished_messages} messages, topics: {state.finished_topics}"
    )
    if state.finished_topics:
        print("To be archived (db archive):")
        rows = [(i, title) for i, title, _ in archive.finished_topics(SHOWN)]
        _names(rows, state.finished_topics)
    _advise(state)


def archive_now() -> None:
    result = archive.run()
    state = archive.status()
    if result is None:
        print(f"Nothing to archive: no finished topics. {_fill(state)}")
    else:
        print(f"Archive: {result.path}")
        print(f"Moved topics: {result.topics}, messages: {result.messages}")
        _names(result.removed, result.topics)
        print(f"Removed old sessions: {result.sessions}. {_fill(state)}")
        if not result.compacted:
            print(
                "The file was not compacted: the database is busy. Space is freed on the next run."
            )
    _advise(state)
