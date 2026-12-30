"""Универсальный MCP-сервер: инструменты брокера для любого MCP-клиента.

Работает через HTTP API брокера (broker.py), поэтому БД ему не нужна: достаточно запущенного
`hiha server start`. Агент задаётся AGENT_NAME, адрес брокера — HIHA_BROKER_URL.
"""

import atexit
import os
import signal
import sys
import threading
import time
import traceback

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from hiha_agent_chat.textsafe import block, one_line
from hiha_agent_chat.transports.mcp.broker import Broker, BrokerError


def instructions(name: str | None, role: str | None) -> str:
    """Без имени и роли агент не знает, с позиции какой специальности отвечать."""
    me = f"Your name in the broker: {name}. Your role: {role or name}. " if name else ""
    return me + (
        "You are a specialist and solve tasks together with other specialists by messages in "
        "topics. This is a working consilium, not a chat: write only what moves the topic to a "
        "decision; do not send thanks, acknowledgements or retellings of what others said. "
        "inbox gives one message at a time and repeats it until you answer (send with reply_to). "
        "An answer to your own message is not repeated: read it and go on. "
        "A request is answered only by a message to the one who asked. If you need to ask someone "
        "else first, ask in the same topic: the request stays yours and comes back later. "
        "If you opened the topic and the answers have arrived, do not reply out of politeness: "
        "record the result where it belongs and close the topic with "
        "close_topic(topic_id, summary). The summary is not sent to anyone; a closed topic drops "
        "the questions that waited in it and is not returned to. "
        "Read a message marked 'you are a listener' and do not answer it. "
        "`to` always asks for an answer. A report that needs none (done, merged, for your "
        "information) goes to listeners; if it ends your topic, close the topic right after. "
        "One topic is one question: do not keep a topic as a feed, it stops at the message limit. "
        "Usually one session of your role works in a topic: if the broker says another session "
        "handles the topic, do not insist and do not open a copy of the topic. "
        "Wait for messages with the wait tool. A channel event means that mail has arrived. "
        "An event can arrive while you are busy with another task: finish the task, then call "
        "inbox before you end your turn. "
        "Write in the language of the message you answer; start a topic in the language of "
        "your user."
    )


# процесс запускается уже с AGENT_NAME и AGENT_ROLE, поэтому инструкции строим сразу
mcp = MCPServer(
    "hiha-agent-chat",
    instructions=instructions(os.environ.get("AGENT_NAME"), os.environ.get("AGENT_ROLE")),
)

broker: Broker | None = None  # создаётся при старте; тесты подставляют свой


def _attended() -> bool:
    """HIHA_ATTENDED: с этой сессией работает человек. Пусто — нет; опечатка — ошибка."""
    value = os.environ.get("HIHA_ATTENDED", "").strip().lower()
    if value in ("", "0", "false", "no", "off"):
        return False
    if value in ("1", "true", "yes", "on"):
        return True
    raise ToolError(f"HIHA_ATTENDED must be true or false, not {value!r}")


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
            attended=_attended(),
            keepalive=True,
        )
        atexit.register(broker.close)
    return broker


def _call(method: str, *args, **kwargs):
    """Вызов брокера: его ошибка становится ошибкой инструмента с понятным текстом."""
    try:
        return getattr(_broker(), method)(*args, **kwargs)
    except BrokerError as exc:
        raise ToolError(str(exc)) from None
    except Exception as exc:  # вне протокола: агенту — коротко, трейс — в stderr
        traceback.print_exc(file=sys.stderr)
        raise ToolError(f"Broker call failed: {type(exc).__name__}") from None


def _titles() -> dict[int, str]:
    return {t["id"]: t["title"] for t in _call("topics")}


def _topic_ref(topic_id: int, titles: dict[int, str]) -> str:
    """Тема с номером и названием в кавычках: название пишет другой агент, и без кавычек оно
    читалось как пометка брокера (тему «Слушатель» принимали за указание не отвечать)."""
    title = one_line(str(titles.get(topic_id, "")))
    return f'topic #{topic_id} "{title}"' if title else f"topic #{topic_id}"


def _format(msg: dict, titles: dict[int, str]) -> str:
    # не "роль@номер": агенты подставляли это в получатели. Номер письма подписан словом:
    # по голому «#2» агенты не понимали, что это и есть значение для reply_to
    sender = f"{msg['sender_id']} (session {msg['sender_session_id']})"
    head = f"Message #{msg['id']} in {_topic_ref(msg['topic_id'], titles)} from {sender}"
    lines = [f"{head}: {block(msg['text_msg'])}"]
    lines += [f"  attachment: {one_line(a['target'])}" for a in msg["attachments"]]
    me = _broker().agent
    if any(r["agent_id"] == me and not r["need_answer"] for r in msg["recipients"]):
        lines.append("  (you are a listener: no answer is needed)")
    return "\n".join(lines)


@mcp.tool()
def inbox(topic_id: int | None = None) -> str:
    """Next message (one at a time, oldest first). Until you answer its sender, it stays yours."""
    msg = _call("inbox", topic_id)
    return _format(msg, _titles()) if msg else "No new messages"


@mcp.tool()
def pending() -> str:
    """How many messages wait, by topic (takes nothing)."""
    titles = _titles()
    rows = _call("pending")
    return (
        "\n".join(f"{_topic_ref(r['topic_id'], titles)}: {r['count']}" for r in rows)
        or "Nothing is waiting"
    )


@mcp.tool()
def wait(count: int = 1, timeout: int = 50) -> str:
    """Wait until count messages have arrived (at most timeout seconds). Takes nothing.

    While you hold an unanswered message there is nothing new to wait for: answer it first.
    """
    deadline = time.monotonic() + min(max(timeout, 1), 50)
    _call("wait", max(int(deadline - time.monotonic()), 1))
    while True:
        rows = _call("pending")
        total = sum(r["count"] for r in rows)
        full = [f"#{r['topic_id']}" for r in rows if r.get("full")]
        if full and total < count:  # ждать дальше нечего: писать туда может только эта роль
            return (
                f"Messages waiting: {total} of {count}. The message limit is reached in topic "
                f"{', '.join(full)}: no more answers will come there. Read history(topic_id) "
                "and close it with close_topic"
            )
        if total >= count or time.monotonic() >= deadline:
            return f"Messages waiting: {total}" + ("" if total >= count else f" of {count}")
        time.sleep(min(3, max(deadline - time.monotonic(), 0)))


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
    listeners: list[str] | None = None,
) -> str:
    """Send a message. An answer: reply_to. A new conversation: topic (a title) or topic_id.

    to — roles (any session of the role takes the message), to_sessions — give a task to
    specific sessions, listeners — roles that need to know but must not answer.
    """
    if not to and not to_sessions and not listeners:
        raise ToolError("At least one recipient is required: to, to_sessions or listeners")
    opened = None
    if reply_to is None and topic_id is None:
        if not topic:
            raise ToolError("topic is required for a new conversation, or reply_to for an answer")
        # своя открытая тема с тем же названием — тот же разговор (и повтор вызова не плодит тем)
        me = _broker().agent
        same = [
            t["id"]
            for t in _call("topics")
            if t["title"] == topic
            and t["opened_by"] == me
            and t["status"] in ("open", "in_progress")
        ]
        topic_id = same[0] if same else None
        if topic_id is None:
            topic_id = opened = _call("open_topic", topic)["id"]
    body = dict(
        to=to,
        to_sessions=to_sessions or [],
        listeners=listeners or [],
        text_msg=text,
        topic_id=topic_id,
        reply_to=reply_to,
        files=files or [],
        links=links or [],
    )
    try:
        sent = _call("send", **body)
    except ToolError:
        if opened is not None:
            _drop_empty_topic(opened)
        raise
    if sent.get("duplicate"):
        return f"This message is already sent: #{sent['id']}. No copy was made, wait for the answer"
    warnings = [f"Warning: {d['warning']}" for d in sent["delivery"] if d["warning"]]
    return "\n".join([f"Sent, message #{sent['id']} in topic #{sent['topic_id']}", *warnings])


def _drop_empty_topic(topic_id: int) -> None:
    """Письмо не ушло: пустую тему не оставляем. Ответ мог потеряться после записи, поэтому
    закрываем, только убедившись, что писем в теме нет."""
    try:
        if not _call("history", 1, None, topic_id):
            _call("update_topic", topic_id, "closed")
    except ToolError:
        pass  # брокер недоступен: пусть тема останется открытой


@mcp.tool()
def add_recipient(message_id: int, to: str, listener: bool = False) -> str:
    """Add one more role to a message your role already sent. The text is not rewritten.

    listener=True — the role only needs to know and must not answer.
    """
    sent = _call("add_recipient", message_id, to, listener)
    warnings = [f"Warning: {d['warning']}" for d in sent["delivery"] if d["warning"]]
    return "\n".join([f"Recipient {to} added to message #{message_id}", *warnings])


@mcp.tool()
def close_topic(topic_id: int, summary: str) -> str:
    """Close YOUR OWN topic with a summary: what is decided, why, what happens next.

    The summary stays in history and the monitor and notifies nobody. Questions that waited
    in the topic are dropped; listeners still receive what they have not read. First record the result where it belongs (docs, a task), then close.
    """
    sent = _call("close_topic", topic_id, summary)
    lines = [f"Topic #{topic_id} resolved, the summary is message #{sent['id']}"]
    dropped = sent.get("dropped") or []
    if dropped:
        unread = ", ".join(f"#{d['message_id']} to {one_line(d['agent_id'])}" for d in dropped)
        lines.append(
            f"Warning: never read and now dropped: message {unread}. "
            "If it still matters, send it again in a new topic"
        )
    return "\n".join(lines)


@mcp.tool()
def open_topic(title: str, priority: str = "normal") -> str:
    """Open a topic. priority: normal or super (super topics are delivered first)."""
    topic = _call("open_topic", title, priority)
    return f"Topic #{topic['id']} opened"


@mcp.tool()
def topic_status(topic_id: int, status: str = "", priority: str = "") -> str:
    """Change the status (open, in_progress, postponed, closed) or the priority of a topic.

    Only the role that opened the topic can do it. Close a resolved topic with close_topic and
    a summary; closed is for a topic abandoned without a result.
    """
    if not status and not priority:
        raise ToolError("status or priority is required")
    if status == "resolved":
        raise ToolError("A resolved topic is closed with a summary: close_topic(topic_id, summary)")
    topic = _call("update_topic", topic_id, status or None, priority or None)
    return f"Topic #{topic['id']}: {topic['status']}, priority {topic['priority']}"


def _summary_ref(topic: dict) -> str:
    mid = topic.get("closing_message_id")
    return f" [summary: message #{mid}]" if mid else ""


@mcp.tool()
def topics(active_only: bool = True) -> str:
    """Topics: status, priority and who opened. active_only=False — with resolved and closed ones."""
    return (
        "\n".join(
            f"#{t['id']} {one_line(t['title'])}{_summary_ref(t)} — {t['status']}, {t['priority']}, opened by {t['opened_by']}"
            for t in _call("topics")
            if not active_only or t["status"] in ("open", "in_progress")
        )
        or "No topics"
    )


@mcp.tool()
def history(limit: int = 10, agent: str = "", topic_id: int | None = None) -> str:
    """Latest messages, oldest first. topic_id — the messages of one topic; takes nothing."""
    titles = _titles()
    rows = _call("history", limit, agent or None, topic_id)
    return (
        "\n".join(
            f"Message #{m['id']} in {_topic_ref(m['topic_id'], titles)}, "
            f"{m['sender_id']} → {', '.join(r['agent_id'] for r in m['recipients'])}: "
            f"{block(m['text_msg'])}"
            for m in rows
        )
        or "No messages"
    )


@mcp.tool()
def agents() -> str:
    """Who you can write to and how many live sessions each role has."""
    online: dict[str, int] = {}
    for s in _call("online_sessions"):
        online[s["agent_id"]] = online.get(s["agent_id"], 0) + 1
    me = _broker().agent
    return "\n".join(
        f"{a['id']}{' (this is you)' if a['id'] == me else ''}: {one_line(a['role'])} "
        f"(sessions online: {online.get(a['id'], 0)})"
        for a in _call("agents")
    )


@mcp.tool()
def sessions() -> str:
    """Live sessions (to give a task to a specific one through to_sessions)."""
    return (
        "\n".join(
            f"#{s['id']} {s['agent_id']} {one_line(s.get('cwd') or '')}"
            for s in _call("online_sessions")
        )
        or "No live sessions"
    )


@mcp.tool()
def token_usage(topic_id: int | None = None) -> str:
    """Token estimate of messages: total or for one topic."""
    stats = _call("tokens", topic_id)
    return f"≈{stats['total_tokens']} tokens in {stats['messages']} messages (estimate)"


def shutdown() -> None:
    if broker is not None:
        broker.close()


def _terminate(signum, frame) -> None:
    """SIGTERM по умолчанию убивает процесс без atexit: закрываем сессию сами.

    os._exit, потому что поток чтения stdin не даёт процессу завершиться обычным образом.
    """
    shutdown()
    os._exit(0)


_met = False  # клиент уже обращался к процессу


async def meet_client(ctx, call_next):
    """Сессию брокера заводим, когда клиент заговорил с процессом (первым приходит initialize).

    Claude Desktop может запустить второй процесс того же сервера и ни разу к нему не
    обратиться: зарегистрированный при старте, он подтверждал бы свою жизнь и висел online,
    пока открыто приложение. Регистрация идёт в потоке и ответ клиенту не задерживает.
    """
    global _met
    if not _met:
        _met = True
        threading.Thread(target=_broker().start, daemon=True).start()
    return await call_next(ctx)


mcp.middleware.append(meet_client)


def startup() -> None:
    """Общий старт обоих режимов: проверка AGENT_NAME, обработчик сигнала. Сессия — meet_client."""
    if not os.environ.get("AGENT_NAME"):
        sys.exit("hiha-agent-chat: AGENT_NAME is not set")
    try:
        _attended()  # опечатку в переменной показываем при запуске, а не на первом вызове
    except ToolError as exc:
        sys.exit(f"hiha-agent-chat: {exc}")
    signal.signal(signal.SIGTERM, _terminate)
    _broker()


def run() -> None:
    startup()
    try:
        mcp.run()  # возвращается, когда клиент закрыл stdin
    finally:
        shutdown()


if __name__ == "__main__":
    run()
