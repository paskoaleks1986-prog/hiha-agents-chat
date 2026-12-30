"""Команды темы и писем: topic, send, inbox, pending (от имени сессии), tokens. Подключаются в cli/__init__.py.

Тонкая обёртка над core.message. Ошибки (нет сессии, закрытая тема, чужая тема) отдаёт main().
"""

import argparse
from datetime import timedelta

from hiha_agent_chat.clock import utcnow
from hiha_agent_chat.models import TopicPriority, TopicStatus
from hiha_agent_chat.schemas.base import MAX_ID
from hiha_agent_chat.textsafe import one_line


def id_arg(value: str) -> int:
    """Числовой id из командной строки: положительный и в пределах SQLite."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number") from None
    if not 1 <= number <= MAX_ID:
        raise argparse.ArgumentTypeError(f"id must be between 1 and {MAX_ID}")
    return number


def register(sub) -> None:
    topic = sub.add_parser("topic", help="Topics")
    topic.set_defaults(_help=topic.print_help)
    cmds = topic.add_subparsers(dest="topic_command")
    listed = cmds.add_parser("list", help="List topics")
    listed.add_argument("--archive", help="Read from an archive (name from `db archive list`)")
    opened = cmds.add_parser("open", help="Open a topic on behalf of a session")
    opened.add_argument("session_id", type=id_arg)
    opened.add_argument("title")
    opened.add_argument("--priority", choices=[p.value for p in TopicPriority], default="normal")
    prio = cmds.add_parser("priority", help="Change topic priority (only the opener's role can)")
    prio.add_argument("session_id", type=id_arg)
    prio.add_argument("topic_id", type=id_arg)
    prio.add_argument("priority", choices=[p.value for p in TopicPriority])
    status = cmds.add_parser("status", help="Change topic status (only the opener's role can)")
    status.add_argument("session_id", type=id_arg)
    status.add_argument("topic_id", type=id_arg)
    status.add_argument("status", choices=[s.value for s in TopicStatus])

    resolve = cmds.add_parser("resolve", help="Close your topic with a summary letter")
    resolve.add_argument("session_id", type=id_arg)
    resolve.add_argument("topic_id", type=id_arg)
    resolve.add_argument("summary")

    send = sub.add_parser("send", help="Send a message on behalf of a session")
    send.add_argument("session_id", type=id_arg)
    send.add_argument("text")
    send.add_argument("--to", nargs="+", default=[], help="Recipient roles (any session takes it)")
    send.add_argument(
        "--to-session", nargs="+", type=id_arg, default=[], help="Assign to these sessions"
    )
    send.add_argument("--listen", nargs="+", default=[], help="Roles that only need to know")
    send.add_argument("-t", "--topic", type=id_arg, help="Topic (for a new thread)")
    send.add_argument("-r", "--reply-to", type=id_arg, help="Message id (topic is taken from it)")
    send.add_argument("--file", action="append", default=[], help="Attached file (repeatable)")
    send.add_argument("--link", action="append", default=[], help="Attached link (repeatable)")

    inbox = sub.add_parser("inbox", help="Take the next message for a session (FIFO)")
    inbox.add_argument("session_id", type=id_arg)
    inbox.add_argument("-t", "--topic", type=id_arg, help="Only this topic")

    tokens = sub.add_parser("tokens", help="Estimated token count of the messages")
    tokens.add_argument("-t", "--topic", type=id_arg, help="Only this topic")
    tokens.add_argument("--agent", help="Only messages sent or received by this agent")
    tokens.add_argument("--days", type=int, help="Only the last N days")
    tokens.add_argument("--archive", help="Read from an archive (name from `db archive list`)")

    pending = sub.add_parser("pending", help="How many messages wait for a session, per topic")
    pending.add_argument("session_id", type=id_arg)


def dispatch(args) -> bool:
    """True, если команда была topic, send, inbox или pending."""
    if args.command not in ("topic", "send", "inbox", "pending", "tokens"):
        return False
    if args.command == "topic" and args.topic_command is None:
        args._help()
        return True

    from hiha_agent_chat.cli.msglog import fmt
    from hiha_agent_chat.core import message

    match args.command:
        case "topic":
            if args.topic_command == "list":
                for t in message.topic_views(args.archive):
                    tag = "  [USER]" if t.attended else ""
                    print(
                        f"#{t.id}  {t.status}  {t.priority}  {one_line(t.title)}  (opened by {t.opened_by}){tag}"
                    )
            elif args.topic_command == "open":
                topic_id = message.open_topic(
                    args.session_id, args.title, TopicPriority(args.priority)
                )
                print(f"Topic #{topic_id} opened")
            elif args.topic_command == "resolve":
                mid = message.resolve_topic(args.session_id, args.topic_id, args.summary)
                print(f"Topic #{args.topic_id} resolved, summary is message #{mid}")
                for message_id, role in message.dropped_questions(args.topic_id):
                    print(f"Warning: message #{message_id} to {role} was never read and is dropped")
            elif args.topic_command == "priority":
                message.set_topic_priority(
                    args.session_id, args.topic_id, TopicPriority(args.priority)
                )
                print(f"Topic #{args.topic_id}: priority {args.priority}")
            else:
                message.set_topic_status(args.session_id, args.topic_id, TopicStatus(args.status))
                print(f"Topic #{args.topic_id}: {args.status}")
        case "send":
            msg_id = message.send(
                args.session_id,
                args.to,
                args.text,
                topic_id=args.topic,
                reply_to=args.reply_to,
                files=args.file,
                links=args.link,
                to_sessions=args.to_session,
                listeners=args.listen,
            )
            print(f"Message #{msg_id} sent")
            for d in message.delivery_status(msg_id):
                if d.warning:
                    print(f"Warning: {d.warning}")
        case "inbox":
            msg = message.inbox(args.session_id, args.topic)
            print(fmt(msg, None) if msg else "No messages")
        case "tokens":
            if args.days is not None and not 0 < args.days <= 3650:
                raise SystemExit("Error: --days must be between 1 and 3650")
            since = utcnow() - timedelta(days=args.days) if args.days else None
            stats = message.token_stats(
                archive=args.archive, topic_id=args.topic, agent_id=args.agent, since=since
            )
            print(f"≈{stats.total_tokens} tokens in {stats.messages} messages (estimate)")
        case "pending":
            counts = message.pending(args.session_id)
            for topic_id, count in sorted(counts.items()):
                print(f"topic #{topic_id}: {count}")
            if not counts:
                print("No messages")
    return True
