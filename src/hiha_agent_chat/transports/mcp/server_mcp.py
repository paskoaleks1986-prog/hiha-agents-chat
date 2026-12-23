"""Универсальный MCP-сервер handoff: только инструменты, для любого MCP-клиента."""

import os
import sys

import query
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy.exc import NoResultFound

NAME = os.environ.get("AGENT_NAME") or sys.exit("handoff: не задан AGENT_NAME")

mcp = MCPServer(
    "handoff",
    instructions=(
        f"Ты агент {NAME}, с другими агентами общаешься письмами. "
        "Читай почту инструментом inbox, отвечай инструментом send с reply_to. "
        "Событие channel от handoff значит, что пришло новое письмо: вызови inbox."
    ),
)


def _titles() -> dict[int, str]:
    return {t.id: t.title for t in query.topics()}


@mcp.tool()
def inbox() -> str:
    """Непрочитанные письма. После вызова они считаются прочитанными."""
    messages, lines = query.inbox(NAME), []
    titles = _titles()
    for m in messages:
        lines.append(f"#{m.id} [{titles[m.topic_id]}] от {m.sender_id}: {m.text_msg}")
        lines += [f"  вложение: {a.target}" for a in m.attachments]
    return "\n".join(lines) or "Новых писем нет"


@mcp.tool()
def send(
    to: list[str],
    text: str,
    reply_to: int | None = None,
    topic: str = "",
    files: list[str] | None = None,
    links: list[str] | None = None,
) -> str:
    """Отправить письмо. Ответ: reply_to = номер письма. Новый разговор: topic."""
    known = [a.id for a in query.agents()]
    if not to or not set(to) <= set(known):
        raise ToolError(f"Нет такого получателя. Есть: {', '.join(known)}")
    if reply_to is None and not topic:
        raise ToolError("Нужен topic для нового разговора или reply_to для ответа")
    try:
        message_id = query.send(
            NAME,
            to,
            text,
            topic_id=query.create_topic(topic) if reply_to is None else None,
            reply_to=reply_to,
            files=files or (),
            links=links or (),
        )
    except NoResultFound:
        raise ToolError(f"Письма #{reply_to} нет") from None
    return f"Отправлено, письмо #{message_id}"


@mcp.tool()
def history(limit: int = 10, agent: str = "") -> str:
    """Последние письма всех агентов или одного, от старых к новым."""
    titles = _titles()
    return (
        "\n".join(
            f"#{m.id} [{titles[m.topic_id]}] {m.sender_id} → "
            f"{', '.join(r.agent_id for r in m.recipients)}: {m.text_msg}"
            for m in query.fetch(limit=limit, agent_id=agent or None)
        )
        or "Писем нет"
    )


@mcp.tool()
def agents() -> str:
    """Кому можно писать."""
    return "\n".join(f"{a.id}: {a.role}" for a in query.agents())


def start() -> None:
    query.register(NAME, os.getcwd(), os.getenv("CLAUDE_CODE_SESSION_ID"))


if __name__ == "__main__":
    start()
    mcp.run()
