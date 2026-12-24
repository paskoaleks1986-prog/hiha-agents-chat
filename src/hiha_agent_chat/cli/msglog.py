import argparse
import pydoc
import sys
import time
from datetime import datetime, timedelta
from functools import partial
from typing import Protocol

from hiha_agent_chat.cli.chat import id_arg
from hiha_agent_chat.clock import to_local, utcnow
from hiha_agent_chat.schemas.cli import MessageOut as Message
from hiha_agent_chat.textsafe import block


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
        topic_id: int | None = None,  # только эта тема
    ) -> list[Message]: ...


def cut(text: str, width: int | None) -> str:
    if width is None or len(text) <= width:
        return text
    return text[:width] + "… [cut]"


def fmt(msg: Message, width: int | None) -> str:
    body = block(cut(msg.text_msg, width))
    # @N — номер сессии, ✓ — письмо взято
    # [USER] — сессия, где работает человек; у писем для агентов (inbox) этих полей нет
    mine = getattr(msg, "attended_sessions", frozenset())
    unanswered = " no reply" if getattr(msg, "closed", False) else " …awaiting"
    to = ", ".join(
        r.agent_id
        + (f"@{r.session_id}" if r.session_id else "")
        + (" [USER]" if r.session_id in mine else "")
        + (" (listener)" if not r.need_answer else "")
        + (" ✓" if r.read_at else "")
        + (unanswered if r.agent_id in getattr(msg, "waiting", ()) else "")
        for r in msg.recipients
    )
    tag = " [USER]" if getattr(msg, "attended", False) else ""
    tag += " [SUMMARY]" if getattr(msg, "summary", False) else ""
    return f"#{msg.id}  {msg.sender_id}@{msg.sender_session_id}{tag} → {to}  {to_local(msg.created_at):%Y-%m-%d %H:%M}  ≈{msg.tokens} tok.\n    {body}\n"


def run(fetch: Fetch, argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="hiha log")
    p.add_argument("-n", type=int, help="how many latest messages (default 10)")
    p.add_argument("--days", type=int, help="for how many days")
    p.add_argument("--agent", help="only this agent")
    p.add_argument("-t", "--topic", type=id_arg, help="one whole topic, in order")
    p.add_argument("--archive", help="read from an archive (name from `db archive list`)")
    p.add_argument("--full", action="store_true", help="do not cut the text")
    p.add_argument("--before", type=id_arg, help="messages older than this id")
    p.add_argument("-f", "--follow", action="store_true", help="wait for new ones")
    args = p.parse_args(argv)
    if args.archive and args.follow:
        p.error("--follow makes no sense for an archive: it never changes")
    if args.archive:
        fetch = partial(fetch, archive=args.archive)
    if args.n is not None and args.n < 1:
        p.error("-n must be positive")
    if args.days is not None and not 0 < args.days <= 3650:
        p.error("--days must be between 1 and 3650")

    width = None if args.full else 200
    since = utcnow() - timedelta(days=args.days) if args.days else None
    limit = args.n or (None if since or args.topic else 10)
    msgs = fetch(
        limit=limit, since=since, agent_id=args.agent, before_id=args.before, topic_id=args.topic
    )

    if not args.follow:
        # как в git log: новые сверху; одну тему читают как разговор, по порядку
        ordered = msgs if args.topic else reversed(msgs)
        text = "\n".join(fmt(m, width) for m in ordered)
        pydoc.pager(text or "No messages")
        return

    last_id = 0
    failures = 0
    try:
        while True:
            for m in msgs:
                print(fmt(m, width), flush=True)
                last_id = m.id
            time.sleep(2)
            try:
                msgs = fetch(after_id=last_id, agent_id=args.agent, topic_id=args.topic)
                failures = 0
            except Exception as exc:  # БД занята или недоступна: ждём, но не бесконечно
                failures += 1
                if failures >= 5:
                    raise
                print(f"Error: {exc}; retrying", file=sys.stderr, flush=True)
                msgs = []
    except KeyboardInterrupt:
        pass
