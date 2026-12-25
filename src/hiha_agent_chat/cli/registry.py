"""Команды agent и session: тонкая обёртка над core.registry. Подключаются в cli/__init__.py."""

import os

from hiha_agent_chat.cli.chat import id_arg


def register(sub) -> None:
    agent = sub.add_parser("agent", help="Manage agents")
    agent.set_defaults(_help=agent.print_help)
    agent_cmds = agent.add_subparsers(dest="agent_command")
    add = agent_cmds.add_parser("add", help="Create an agent or update it")
    add.add_argument("id")
    add.add_argument("--role", required=True)
    add.add_argument("--soul")
    agent_cmds.add_parser("list", help="List agents")
    show = agent_cmds.add_parser("show", help="Show one agent")
    show.add_argument("id")

    session = sub.add_parser("session", help="Manage agent sessions")
    session.set_defaults(_help=session.print_help)
    cmds = session.add_subparsers(dest="session_command")
    start = cmds.add_parser("start", help="Register a new session of an agent")
    start.add_argument("agent_id")
    start.add_argument("--pid", type=id_arg)
    start.add_argument("--cwd", default=os.getcwd(), help="Working directory (default: current)")
    start.add_argument(
        "--runtime-session", help="Session id in the external runtime (e.g. Claude Code)"
    )
    start.add_argument("--attended", action="store_true", help="A human works with this session")
    lst = cmds.add_parser("list", help="List sessions (history included)")
    lst.add_argument("--agent", help="Only this agent")
    lst.add_argument("--online", action="store_true", help="Only online sessions")
    show = cmds.add_parser("show", help="Show one session")
    show.add_argument("id", type=id_arg)
    for name, text in (
        ("heartbeat", "Extend the session lease"),
        ("stop", "Mark the session offline"),
    ):
        cmds.add_parser(name, help=text).add_argument("id", type=id_arg)
    cmds.add_parser("expire", help="Mark sessions with an expired lease offline")


def _session_line(s) -> str:
    state = s.status
    tag = "  [USER]" if getattr(s, "attended", False) else ""
    tag += "  keepalive" if getattr(s, "keepalive", False) else ""
    return f"#{s.id}  {s.agent_id}  {state}  pid={s.pid or '-'}  lease until {s.lease_expires_at:%H:%M:%S}{tag}"


def dispatch(args) -> bool:
    """True, если команда была agent или session."""
    if args.command not in ("agent", "session"):
        return False
    if getattr(args, f"{args.command}_command") is None:
        args._help()
        return True

    from hiha_agent_chat.core import registry
    from hiha_agent_chat.schemas.registry import AgentIn, SessionIn

    match args.command, getattr(args, f"{args.command}_command"):
        case "agent", "add":
            a, created = registry.register_agent(
                AgentIn(id=args.id, role=args.role, soul=args.soul)
            )
            print(f"Agent {a.id} {'created' if created else 'updated'}")
        case "agent", "list":
            for a in registry.list_agents():
                print(f"{a.id}  {a.role}")
        case "agent", "show":
            print(registry.get_agent(args.id).model_dump_json(indent=2))
        case "session", "start":
            s = registry.register_session(
                SessionIn(
                    agent_id=args.agent_id,
                    pid=args.pid,
                    cwd=args.cwd,
                    runtime_session_id=args.runtime_session,
                    attended=args.attended,
                )
            )
            print(_session_line(registry.session_view(s.id)))
            print(f"token: {s.token}  (shown once; needed for actions through the API)")
        case "session", "list":
            for s in registry.session_views():
                if args.agent and s.agent_id != args.agent:
                    continue
                if args.online and s.status != "online":
                    continue
                print(_session_line(s))
        case "session", "show":
            print(registry.session_view(args.id).model_dump_json(indent=2))
        case "session", "heartbeat":
            registry.heartbeat(args.id, ping=True)
            print(_session_line(registry.session_view(args.id)))
        case "session", "stop":
            print(_session_line(registry.unregister_session(args.id)))
        case "session", "expire":
            print(f"Sessions closed: {registry.expire_sessions()}")
    return True
