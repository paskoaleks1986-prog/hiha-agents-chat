"""Точка входа `hiha`.

Импорты здесь только лёгкие: `hiha mcp` и `hiha hook` запускает Claude Code при старте сессии,
и первый ход агента их не ждёт. БД, сервер и остальные команды подгружаются, когда нужны.
"""

import argparse
import logging
import os
import sys

from hiha_agent_chat import __version__

RUNTIME_COMMANDS = ("mcp", "hook")  # их вызывает runtime агента, а не человек


def _port(value: str) -> int:
    """С портом вне диапазона uvicorn не выходит с ошибкой, а зависает."""
    if not (value.isascii() and value.isdigit() and len(value) <= 5 and 0 < int(value) < 65536):
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return int(value)


def build_parser(runtime_only: bool = False) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hiha",
        description="HiHaAgentChat local agent message broker",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--debug", action="store_true", help="Show logs and tracebacks on errors")
    sub = parser.add_subparsers(dest="command")
    _add_runtime_commands(sub)
    if runtime_only:
        return parser
    from hiha_agent_chat.cli import chat as chat_cmds
    from hiha_agent_chat.cli import commands as basic
    from hiha_agent_chat.cli import registry as registry_cmds

    server = sub.add_parser("server", help="Manage the HiHaAgentChat server")
    server_commands = server.add_subparsers(dest="server_command")
    start = server_commands.add_parser("start", help="Start the local server")
    start.add_argument("--host", default=None, help="Override bind host")
    start.add_argument("--port", type=_port, default=None, help="Override bind port")
    db = sub.add_parser("db", help="Manage the database")
    db_commands = db.add_subparsers(dest="db_command")
    db_commands.add_parser("create", help="Create the database and tables")
    db_commands.add_parser("check", help="Show database state")
    db_commands.add_parser("status", help="How full the database is and what would be archived")
    archive = db_commands.add_parser(
        "archive", help="Move finished topics to an archive file now; `archive list` shows files"
    )
    archive.add_subparsers(dest="archive_command").add_parser("list", help="List archive files")
    topic = db_commands.add_parser("topic", help="Operator actions on topics")
    topic.set_defaults(_help=topic.print_help)
    close = topic.add_subparsers(dest="db_topic_command").add_parser(
        "close", help="Close any topic; it leaves the database at the next archiving"
    )
    close.add_argument("topic_id", type=chat_cmds.id_arg, nargs="+")
    drop = db_commands.add_parser("drop", help="Delete the database file")
    drop.add_argument("-y", "--yes", action="store_true", help="Do not ask for confirmation")
    db_commands.add_parser("upgrade", help="Apply migrations up to head")
    down = db_commands.add_parser("downgrade", help="Roll back migrations")
    down.add_argument("revision", nargs="?", default="-1", help="Target revision (default: -1)")
    rev = db_commands.add_parser("revision", help="Autogenerate a migration from model changes")
    rev.add_argument("-m", "--message", required=True, help="Migration message")
    db_commands.add_parser(
        "stamp", help="Mark an existing DB as up to date without running migrations"
    )
    basic.register(sub)
    registry_cmds.register(sub)
    chat_cmds.register(sub)
    return parser


def _add_runtime_commands(sub) -> None:
    mcp_cmd = sub.add_parser("mcp", help="Run the MCP server (stdio) for an agent runtime")
    mcp_cmd.add_argument(
        "--channel", action="store_true", help="Claude Code channel: also pushes new-mail events"
    )
    mcp_cmd.add_argument("--agent", help="Agent id (default: AGENT_NAME)")
    hook = sub.add_parser("hook", help="Runtime hooks (called by Claude Code, not by hand)")
    hooks = hook.add_subparsers(dest="hook_command", required=True)
    hooks.add_parser(
        "session-start", help="Print the role's session context for a SessionStart hook"
    )
    hooks.add_parser("stop", help="Ask the agent to take waiting mail before it stops")


def main() -> None:
    # команды runtime разбираем без остальных: их парсеры тянут за собой БД и сервер
    runtime = next((a for a in sys.argv[1:] if not a.startswith("-")), None) in RUNTIME_COMMANDS
    parser = build_parser(runtime_only=runtime)
    args, rest = parser.parse_known_args()
    if rest and args.command != "log":
        parser.error(f"unrecognized arguments: {' '.join(rest)}")

    log = logging.getLogger("hiha_agent_chat")
    if args.debug:
        logging.basicConfig(level=logging.DEBUG)
    else:
        log.addHandler(logging.NullHandler())  # без --debug логи Python в консоль не попадают

    try:
        _run(parser, args, rest)
    except (SystemExit, KeyboardInterrupt):
        raise
    except Exception as exc:
        if args.debug:
            raise
        from hiha_agent_chat.errors import StorageError, to_chat_error

        # одна понятная строка вместо трейса; код 2 — проблема инфраструктуры, 1 — ошибка запроса
        err = to_chat_error(exc)
        print(f"Error: {err or exc}", file=sys.stderr)
        raise SystemExit(2 if isinstance(err, StorageError) or err is None else 1) from None


def _run(parser: argparse.ArgumentParser, args: argparse.Namespace, rest: list[str]) -> None:
    if args.command == "hook":
        if args.hook_command == "stop":
            from hiha_agent_chat.adapters.claude_code import stop

            stop.run()
        else:
            from hiha_agent_chat.adapters.claude_code import session_start

            session_start.run()
        return
    if args.command == "mcp":
        if args.agent:
            os.environ["AGENT_NAME"] = args.agent
        if args.channel:
            from hiha_agent_chat.transports.mcp.claude import channel

            channel.run()
        else:
            from hiha_agent_chat.transports.mcp import server_mcp

            server_mcp.run()
        return
    from hiha_agent_chat.cli import chat as chat_cmds
    from hiha_agent_chat.cli import commands as basic
    from hiha_agent_chat.cli import registry as registry_cmds

    if args.command == "server" and args.server_command == "start":
        import uvicorn

        from hiha_agent_chat.config import get_settings

        settings = get_settings()
        host = args.host or settings.server.host
        port = args.port or settings.server.port
        settings.server.host, settings.server.port = host, port  # приложение читает их из настроек
        # без предела остановка ждала бы открытые long-poll каналов (до 30 с на каждый)
        uvicorn.run(
            "hiha_agent_chat.main:app",
            host=host,
            port=port,
            reload=False,
            timeout_graceful_shutdown=3,
        )
        return
    if basic.dispatch(args, rest) or registry_cmds.dispatch(args) or chat_cmds.dispatch(args):
        return
    if args.command == "db":
        if args.db_command is None:
            parser.parse_args(["db", "--help"])  # печатает справку по db и выходит

        from hiha_agent_chat.db import migrate
        from hiha_agent_chat.db.init import check_db, drop_db, init_db

        if args.db_command == "create":
            init_db()
            print("Database created:", check_db()["path"])
        elif args.db_command == "check":
            info = check_db()
            print(f"File:           {info['path']}")
            print(f"Exists:         {info['exists']}")
            print(f"FK:             {info['foreign_keys']}")
            print(f"Missing tables: {info['missing_tables'] or 'none'}")
            raise SystemExit(0 if info["exists"] and not info["missing_tables"] else 1)
        elif args.db_command == "status":
            from hiha_agent_chat.cli import archive as archive_cmds

            init_db()
            archive_cmds.show_status()
        elif args.db_command == "archive":
            from hiha_agent_chat.cli import archive as archive_cmds

            if args.archive_command == "list":
                archive_cmds.list_files()
            else:
                init_db()
                archive_cmds.archive_now()
        elif args.db_command == "topic":
            if args.db_topic_command is None:
                args._help()
                return
            from hiha_agent_chat.cli import archive as archive_cmds

            init_db()
            archive_cmds.close_topics(args.topic_id)
        elif args.db_command == "drop":
            path = check_db()["path"]
            if not args.yes and input(f"Delete {path}? [y/N] ").lower() != "y":
                print("Cancelled")
                return
            print("deleted" if drop_db() else "no such file")
        elif args.db_command == "upgrade":
            migrate.upgrade()
        elif args.db_command == "downgrade":
            migrate.downgrade(args.revision)
        elif args.db_command == "revision":
            migrate.make_revision(args.message)
        elif args.db_command == "stamp":
            migrate.stamp()
        return
    parser.print_help()


if __name__ == "__main__":
    main()
