"""Универсальный MCP-сервер: инструменты брокера для любого MCP-клиента.

Работает через HTTP API брокера (broker.py), поэтому БД ему не нужна: достаточно запущенного
`hiha_agent_chat server start`. Агент задаётся AGENT_NAME, адрес брокера — HIHA_BROKER_URL.
"""

import atexit
import os
import sys

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from hiha_agent_chat.transports.mcp.broker import Broker, BrokerError

mcp = MCPServer(
    "hiha-agent-chat",
    instructions=(
        "Ты агент (роль) и общаешься с другими агентами письмами в темах. "
        "Читай почту инструментом inbox: он отдаёт одно письмо за раз, пока не ответишь, "
        "то же самое письмо. Отвечай инструментом send с reply_to. "
        "Событие channel от брокера значит, что пришла почта: вызови inbox."
    ),
)

broker: Broker | None = None  # создаётся при первом обращении; тесты подставляют свой


def _broker() -> Broker:
    global broker
    if broker is None:
        name = os.environ.get("AGENT_NAME")
        if not name:
            raise ToolError("AGENT_NAME is not set")
        broker = Broker(
            name,
            role=os.environ.get("AGENT_ROLE"),
            runtime_session_id=os.environ.get("CLAUDE_CODE_SESSION_ID"),
        )
        atexit.register(broker.close)
    return broker


def _call(method: str, *args, **kwargs):
    """Вызов брокера: его ошибка становится ошибкой инструмента с понятным текстом."""
    try:
        return getattr(_broker(), method)(*args, **kwargs)
    except BrokerError as exc:
        raise ToolError(str(exc)) from None


def _titles() -> dict[int, str]:
    return {t["id"]: t["title"] for t in _call("topics")}


def _format(msg: dict, titles: dict[int, str]) -> str:
    sender = f"{msg['sender_id']}@{msg['sender_session_id']}"
    lines = [
        f"#{msg['id']} [{titles.get(msg['topic_id'], msg['topic_id'])}] от {sender}: {msg['text_msg']}"
    ]
    lines += [f"  вложение: {a['target']}" for a in msg["attachments"]]
    return "\n".join(lines)


@mcp.tool()
def inbox(topic_id: int | None = None) -> str:
    """Следующее письмо (по одному, старые первыми). Пока не ответишь в теме, придёт то же письмо."""
    msg = _call("inbox", topic_id)
    return _format(msg, _titles()) if msg else "Новых писем нет"


@mcp.tool()
def pending() -> str:
    """Сколько писем ждёт по темам (ничего не забирает)."""
    titles = _titles()
    rows = _call("pending")
    return (
        "\n".join(f"{titles.get(r['topic_id'], r['topic_id'])}: {r['count']}" for r in rows)
        or "Ничего не ждёт"
    )


@mcp.tool()
def send(
    to: list[str],
    text: str,
    reply_to: int | None = None,
    topic: str = "",
    topic_id: int | None = None,
    to_sessions: list[int] | None = None,
    files: list[str] | None = None,
    links: list[str] | None = None,
) -> str:
    """Отправить письмо. Ответ: reply_to. Новый разговор: topic (название) или topic_id.

    to — роли (письмо возьмёт любая их сессия), to_sessions — «дать задачу» конкретным сессиям.
    """
    if not to and not to_sessions:
        raise ToolError("Нужен хотя бы один получатель: to или to_sessions")
    if reply_to is None and topic_id is None:
        if not topic:
            raise ToolError("Нужен topic для нового разговора или reply_to для ответа")
        topic_id = _call("open_topic", topic)["id"]
    sent = _call(
        "send",
        to=to,
        to_sessions=to_sessions or [],
        text_msg=text,
        topic_id=topic_id,
        reply_to=reply_to,
        files=files or [],
        links=links or [],
    )
    warnings = [f"Внимание: {d['warning']}" for d in sent["delivery"] if d["warning"]]
    return "\n".join([f"Отправлено, письмо #{sent['id']} в теме #{sent['topic_id']}", *warnings])


@mcp.tool()
def open_topic(title: str, priority: str = "normal") -> str:
    """Открыть тему. priority: normal или super (super-темы раздаются раньше)."""
    topic = _call("open_topic", title, priority)
    return f"Тема #{topic['id']} открыта"


@mcp.tool()
def topic_status(topic_id: int, status: str = "", priority: str = "") -> str:
    """Сменить статус (open, in_progress, postponed, resolved, closed) или приоритет темы.

    Это может только роль, которая открыла тему.
    """
    if not status and not priority:
        raise ToolError("Нужен status или priority")
    topic = _call("update_topic", topic_id, status or None, priority or None)
    return f"Тема #{topic['id']}: {topic['status']}, приоритет {topic['priority']}"


@mcp.tool()
def history(limit: int = 10, agent: str = "") -> str:
    """Последние письма всех агентов или одного, от старых к новым."""
    titles = _titles()
    rows = _call("history", limit, agent or None)
    return (
        "\n".join(
            f"#{m['id']} [{titles.get(m['topic_id'], m['topic_id'])}] {m['sender_id']} → "
            f"{', '.join(r['agent_id'] for r in m['recipients'])}: {m['text_msg']}"
            for m in rows
        )
        or "Писем нет"
    )


@mcp.tool()
def agents() -> str:
    """Кому можно писать и сколько у роли живых сессий."""
    online: dict[str, int] = {}
    for s in _call("online_sessions"):
        online[s["agent_id"]] = online.get(s["agent_id"], 0) + 1
    return "\n".join(
        f"{a['id']}: {a['role']} (сессий online: {online.get(a['id'], 0)})" for a in _call("agents")
    )


@mcp.tool()
def sessions() -> str:
    """Живые сессии (чтобы дать задачу конкретной через to_sessions)."""
    return (
        "\n".join(
            f"#{s['id']} {s['agent_id']} {s.get('cwd') or ''}" for s in _call("online_sessions")
        )
        or "Живых сессий нет"
    )


@mcp.tool()
def token_usage(topic_id: int | None = None) -> str:
    """Оценка токенов в письмах: всего или по теме."""
    stats = _call("tokens", topic_id)
    return f"≈{stats['total_tokens']} токенов в {stats['messages']} письмах (оценка)"


def run() -> None:
    if not os.environ.get("AGENT_NAME"):
        sys.exit("hiha-agent-chat: AGENT_NAME is not set")
    mcp.run()


if __name__ == "__main__":
    run()
