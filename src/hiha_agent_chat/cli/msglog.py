import argparse
import pydoc
import time
from datetime import datetime, timedelta
from typing import Protocol

from hiha_agent_chat.clock import to_local, utcnow
from hiha_agent_chat.schemas.cli import MessageOut as Message


class Fetch(Protocol):
    """Достаёт письма из твоего хранилища, всегда от старых к новым."""

    def __call__(
        self,
        *,
        limit: int | None = None,  # только N самых новых
        after_id: int | None = None,  # только новее этого id
        before_id: int | None = None,  # только старше этого id
        since: datetime | None = None,  # только не раньше этого времени
        agent_id: str | None = None,  # только этот агент
    ) -> list[Message]: ...


def cut(text: str, width: int | None) -> str:
    if width is None or len(text) <= width:
        return text
    return text[:width] + "… [обрезано]"


def fmt(msg: Message, width: int | None) -> str:
    body = cut(msg.text_msg, width).replace("\n", "\n    ")
    to = ", ".join(r.agent_id for r in msg.recipients)
    return f"#{msg.id}  {msg.sender_id} → {to}  {to_local(msg.created_at):%Y-%m-%d %H:%M}\n    {body}\n"


def run(fetch: Fetch, argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="hiha_agent_chat log")
    p.add_argument("-n", type=int, help="сколько последних писем (по умолчанию 10)")
    p.add_argument("--days", type=int, help="за сколько дней")
    p.add_argument("--agent", help="только этот агент")
    p.add_argument("--full", action="store_true", help="не обрезать текст")
    p.add_argument("--before", type=int, help="письма старше этого id")
    p.add_argument("-f", "--follow", action="store_true", help="ждать новые")
    args = p.parse_args(argv)

    width = None if args.full else 200
    since = utcnow() - timedelta(days=args.days) if args.days else None
    limit = args.n or (None if since else 10)
    msgs = fetch(limit=limit, since=since, agent_id=args.agent, before_id=args.before)

    if not args.follow:
        # как в git log: новые сверху, длинный вывод в pager
        text = "\n".join(fmt(m, width) for m in reversed(msgs))
        pydoc.pager(text or "Писем нет")
        return

    last_id = 0
    try:
        while True:
            for m in msgs:
                print(fmt(m, width), flush=True)
                last_id = m.id
            time.sleep(2)
            msgs = fetch(after_id=last_id, agent_id=args.agent)
    except KeyboardInterrupt:
        pass
