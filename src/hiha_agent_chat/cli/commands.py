"""Команды log и user. Подключаются в cli/__init__.py: register() добавляет парсеры, dispatch() выполняет.

Тяжёлые импорты (БД) внутри обработчиков, чтобы `--help` не создавал движки.
"""

import getpass


def register(commands) -> None:
    # аргументы log разбирает msglog.run: cli.main отдаёт их как остаток parse_known_args
    commands.add_parser("log", help="Show the message log", add_help=False)

    user = commands.add_parser("user", help="Manage monitor users")
    user_commands = user.add_subparsers(dest="user_command")
    add = user_commands.add_parser("add", help="Create a user or change the password")
    add.add_argument("login", nargs="?", help="Login (asked if omitted)")


def dispatch(args, rest: list[str]) -> bool:
    """True, если команда была log или user. rest — неразобранные аргументы (для log)."""
    if args.command == "log":
        from hiha_agent_chat.cli import msglog
        from hiha_agent_chat.storage.repositories import chat

        msglog.run(chat.fetch, rest)
        return True

    if args.command == "user":
        if args.user_command != "add":
            print("usage: hiha_agent_chat user add [login]")
            return True
        from hiha_agent_chat.storage.repositories import user

        login = args.login or input("Логин: ")
        password = getpass.getpass("Пароль: ")
        if not login or not password:
            print("Логин и пароль не могут быть пустыми")
        elif password != getpass.getpass("Повтор пароля: "):
            print("Пароли не совпали")
        else:
            user.add_user(login, password)
            print(f"Пользователь {login} сохранён")
        return True

    return False
