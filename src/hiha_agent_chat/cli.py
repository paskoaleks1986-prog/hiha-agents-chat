import argparse

import uvicorn # type: ignore

from hiha_agent_chat import __version__
from hiha_agent_chat.config.loader import load_settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hiha_agent_chat",
        description="HiHaAgentChat local agent message broker",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command")

    server = commands.add_parser("server", help="Manage the HiHaAgentChat server")
    server_commands = server.add_subparsers(dest="server_command")
    start = server_commands.add_parser("start", help="Start the local server")
    start.add_argument("--config", default=None, help="Path to YAML configuration")
    start.add_argument("--host", default=None, help="Override bind host")
    start.add_argument("--port", type=int, default=None, help="Override bind port")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "server" and args.server_command == "start":
        settings = load_settings(args.config)
        host = args.host or settings.server.host
        port = args.port or settings.server.port
        uvicorn.run("hiha_agent_chat.main:app", host=host, port=port, reload=False)
        return

    parser.print_help()


if __name__ == "__main__":
    main()
