import argparse

import uvicorn  # type: ignore

from hiha_agent_chat import __version__
from hiha_agent_chat.cli import commands as basic
from hiha_agent_chat.cli import registry as registry_cmds
from hiha_agent_chat.config import get_settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hiha_agent_chat",
        description="HiHaAgentChat local agent message broker",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")

    server = sub.add_parser("server", help="Manage the HiHaAgentChat server")
    server_commands = server.add_subparsers(dest="server_command")
    start = server_commands.add_parser("start", help="Start the local server")
    start.add_argument("--host", default=None, help="Override bind host")
    start.add_argument("--port", type=int, default=None, help="Override bind port")
    db = sub.add_parser("db", help="Manage the database")
    db_commands = db.add_subparsers(dest="db_command")
    db_commands.add_parser("create", help="Create the database and tables")
    db_commands.add_parser("check", help="Show database state")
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
    return parser


def main() -> None:
    parser = build_parser()
    args, rest = parser.parse_known_args()
    if rest and args.command != "log":
        parser.error(f"unrecognized arguments: {' '.join(rest)}")

    if args.command == "server" and args.server_command == "start":
        settings = get_settings()
        host = args.host or settings.server.host
        port = args.port or settings.server.port
        uvicorn.run("hiha_agent_chat.main:app", host=host, port=port, reload=False)
        return
    if basic.dispatch(args, rest) or registry_cmds.dispatch(args):
        return
    if args.command == "db":
        if args.db_command is None:
            parser.parse_args(["db", "--help"])  # печатает справку по db и выходит

        from hiha_agent_chat.db import migrate
        from hiha_agent_chat.db.init import check_db, drop_db, init_db

        if args.db_command == "create":
            init_db()
            print("БД создана:", check_db()["path"])
        elif args.db_command == "check":
            info = check_db()
            print(f"Файл:       {info['path']}")
            print(f"Существует: {info['exists']}")
            print(f"FK:         {info['foreign_keys']}")
            print(f"Нет таблиц: {info['missing_tables'] or 'нет, всё на месте'}")
            raise SystemExit(0 if info["exists"] and not info["missing_tables"] else 1)
        elif args.db_command == "drop":
            path = check_db()["path"]
            if not args.yes and input(f"Удалить {path}? [y/N] ").lower() != "y":
                print("Отменено")
                return
            print("удалена" if drop_db() else "файла нет")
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
