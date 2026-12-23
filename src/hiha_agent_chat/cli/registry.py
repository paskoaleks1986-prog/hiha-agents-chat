"""Команды agent и session: тонкая обёртка над core.registry. Подключаются в cli/__init__.py."""

import os


def register(sub) -> None:
    agent = sub.add_parser("agent", help="Manage agents")
    agent.set_defaults(_help=agent.print_help)
    agent_cmds = agent.add_subparsers(dest="agent_command")
    add = agent_cmds.add_parser("add", help="Create an agent or update it")
    add.add_argument("id")
    add.add_argument("--role", required=True)
    add.add_argument("--soul")
    add.add_argument("--cwd", default=os.getcwd(), help="Working directory (default: current)")
    agent_cmds.add_parser("list", help="List agents")
    show = agent_cmds.add_parser("show", help="Show one agent")
    show.add_argument("id")

    session = sub.add_parser("session", help="Manage agent sessions")
    session.set_defaults(_help=session.print_help)
    cmds = session.add_subparsers(dest="session_command")
    start = cmds.add_parser("start", help="Register a new session of an agent")
    start.add_argument("agent_id")
    start.add_argument("--pid", type=int)
    start.add_argument(
        "--runtime-session", help="Session id in the external runtime (e.g. Claude Code)"
    )
    lst = cmds.add_parser("list", help="List sessions (history included)")
    lst.add_argument("--agent", help="Only this agent")
    lst.add_argument("--online", action="store_true", help="Only online sessions")
    show = cmds.add_parser("show", help="Show one session")
    show.add_argument("id", type=int)
    for name, text in (
        ("heartbeat", "Extend the session lease"),
        ("stop", "Mark the session offline"),
    ):
        cmds.add_parser(name, help=text).add_argument("id", type=int)
    cmds.add_parser("expire", help="Mark sessions with an expired lease offline")


def _session_line(s) -> str:
    state = "online" if s.online else "offline"
    return f"#{s.id}  {s.agent_id}  {state}  pid={s.pid or '-'}  lease до {s.lease_expires_at:%H:%M:%S}"


def dispatch(args) -> bool:
    """True, если команда была agent или session."""
    if args.command not in ("agent", "session"):
        return False
    if getattr(args, f"{args.command}_command") is None:
        args._help()
        return True

    from hiha_agent_chat.core import registry
    from hiha_agent_chat.schemas.registry import AgentIn, SessionIn

    try:
        match args.command, getattr(args, f"{args.command}_command"):
            case "agent", "add":
                a = registry.register_agent(
                    AgentIn(id=args.id, role=args.role, soul=args.soul, cwd=args.cwd)
                )
                print(f"Агент {a.id} сохранён")
            case "agent", "list":
                for a in registry.list_agents():
                    print(f"{a.id}  {a.role}  {a.cwd}")
            case "agent", "show":
                print(registry.get_agent(args.id).model_dump_json(indent=2))
            case "session", "start":
                s = registry.register_session(
                    SessionIn(
                        agent_id=args.agent_id,
                        pid=args.pid,
                        runtime_session_id=args.runtime_session,
                    )
                )
                print(_session_line(s))
            case "session", "list":
                found = (
                    registry.list_online_sessions(args.agent)
                    if args.online
                    else registry.list_sessions(args.agent)
                )
                for s in found:
                    print(_session_line(s))
            case "session", "show":
                print(registry.get_session(args.id).model_dump_json(indent=2))
            case "session", "heartbeat":
                print(_session_line(registry.heartbeat(args.id)))
            case "session", "stop":
                print(_session_line(registry.unregister_session(args.id)))
            case "session", "expire":
                print(f"Закрыто сессий: {registry.expire_sessions()}")
    except registry.RegistryError as e:
        raise SystemExit(f"Ошибка: {e}")
    return True
