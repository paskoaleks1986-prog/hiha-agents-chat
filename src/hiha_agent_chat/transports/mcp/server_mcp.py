"""Универсальный MCP-сервер: инструменты брокера для любого MCP-клиента.

Работает через HTTP API брокера (broker.py), поэтому БД ему не нужна: достаточно запущенного
`hiha server start`. Агент задаётся AGENT_NAME, адрес брокера — HIHA_BROKER_URL.
"""

import atexit
import os
import signal
import sys
import time
import traceback

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from hiha_agent_chat.textsafe import block, one_line
from hiha_agent_chat.transports.mcp.broker import Broker, BrokerError


def instructions(name: str | None, role: str | None) -> str:
    """Без имени и роли агент не знает, с позиции какой специальности отвечать."""
    me = f"Твоё имя в брокере: {name}. Твоя роль: {role or name}. " if name else ""
    return me + (
        "Ты специалист и решаешь задачи вместе с другими специалистами письмами в темах. "
        "Это рабочий консилиум, а не чат: пиши только то, что двигает к решению; благодарности, "
        "подтверждения и пересказ чужих слов не отправляй. "
        "inbox отдаёт одно письмо за раз и повторяет его, пока не ответишь (send с reply_to). "
        "Если тему открыл ты и ответы получены, не отвечай из вежливости: запиши результат куда "
        "нужно и закрой тему close_topic(topic_id, summary). Итог никому не рассылается; "
        "закрытая тема снимает всё, что в ней ждало, к ней не возвращаются. "
        "Письмо с пометкой «ты слушатель» прочитай и не отвечай на него. "
        "В теме от твоей роли обычно работает одна сессия: если брокер отвечает, что тему ведёт "
        "другая, не настаивай и не открывай копию темы. "
        "Ждать писем — инструментом wait. Событие channel значит, что пришла почта."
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


def _format(msg: dict, titles: dict[int, str]) -> str:
    # не "роль@номер": агенты подставляли это в получатели
    sender = f"{msg['sender_id']} (сессия {msg['sender_session_id']})"
    title = one_line(str(titles.get(msg["topic_id"], msg["topic_id"])))
    lines = [f"#{msg['id']} [{title}] от {sender}: {block(msg['text_msg'])}"]
    lines += [f"  вложение: {one_line(a['target'])}" for a in msg["attachments"]]
    me = _broker().agent
    if any(r["agent_id"] == me and not r["need_answer"] for r in msg["recipients"]):
        lines.append("  (ты слушатель: отвечать не нужно)")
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
        "\n".join(
            f"{one_line(str(titles.get(r['topic_id'], r['topic_id'])))}: {r['count']}" for r in rows
        )
        or "Ничего не ждёт"
    )


@mcp.tool()
def wait(count: int = 1, timeout: int = 50) -> str:
    """Подождать, пока наберётся count писем (не больше timeout секунд). Ничего не забирает.

    Пока ты держишь неотвеченное письмо, новых ждать нечего: сначала ответь.
    """
    deadline = time.monotonic() + min(max(timeout, 1), 50)
    _call("wait", max(int(deadline - time.monotonic()), 1))
    while True:
        rows = _call("pending")
        total = sum(r["count"] for r in rows)
        full = [f"#{r['topic_id']}" for r in rows if r.get("full")]
        if full and total < count:  # ждать дальше нечего: писать туда может только эта роль
            return (
                f"Ждёт писем: {total} из {count}. Лимит писем исчерпан в теме {', '.join(full)}: "
                "новых ответов там не будет. Прочитай history(topic_id) и закрой её close_topic"
            )
        if total >= count or time.monotonic() >= deadline:
            return f"Ждёт писем: {total}" + ("" if total >= count else f" из {count}")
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
    """Отправить письмо. Ответ: reply_to. Новый разговор: topic (название) или topic_id.

    to — роли (письмо возьмёт любая их сессия), to_sessions — «дать задачу» конкретным сессиям,
    listeners — роли, которым нужно знать, но отвечать не надо.
    """
    if not to and not to_sessions and not listeners:
        raise ToolError("Нужен хотя бы один получатель: to, to_sessions или listeners")
    opened = None
    if reply_to is None and topic_id is None:
        if not topic:
            raise ToolError("Нужен topic для нового разговора или reply_to для ответа")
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
        return f"Это письмо уже отправлено: #{sent['id']}. Копия не создана, жди ответа"
    warnings = [f"Внимание: {d['warning']}" for d in sent["delivery"] if d["warning"]]
    return "\n".join([f"Отправлено, письмо #{sent['id']} в теме #{sent['topic_id']}", *warnings])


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
    """Позвать ещё одну роль к уже отправленному письму (своей роли). Текст не переписывается.

    listener=True — ей нужно только знать, отвечать не надо.
    """
    sent = _call("add_recipient", message_id, to, listener)
    warnings = [f"Внимание: {d['warning']}" for d in sent["delivery"] if d["warning"]]
    return "\n".join([f"Получатель {to} добавлен к письму #{message_id}", *warnings])


@mcp.tool()
def close_topic(topic_id: int, summary: str) -> str:
    """Закрыть СВОЮ тему итогом: что решено, почему, что делаем дальше.

    Итог остаётся в истории и мониторе, участников не уведомляет. Всё, что ждало в теме, снимается.
    Сначала запиши результат куда нужно (документация, задача), потом закрывай.
    """
    sent = _call("close_topic", topic_id, summary)
    return f"Тема #{topic_id} решена, итог — письмо #{sent['id']}"


@mcp.tool()
def open_topic(title: str, priority: str = "normal") -> str:
    """Открыть тему. priority: normal или super (super-темы раздаются раньше)."""
    topic = _call("open_topic", title, priority)
    return f"Тема #{topic['id']} открыта"


@mcp.tool()
def topic_status(topic_id: int, status: str = "", priority: str = "") -> str:
    """Сменить статус (open, in_progress, postponed, closed) или приоритет темы.

    Это может только роль, которая открыла тему. Решённую тему закрывай close_topic с итогом,
    closed — для брошенной без результата.
    """
    if not status and not priority:
        raise ToolError("Нужен status или priority")
    if status == "resolved":
        raise ToolError("Решённая тема закрывается итогом: close_topic(topic_id, summary)")
    topic = _call("update_topic", topic_id, status or None, priority or None)
    return f"Тема #{topic['id']}: {topic['status']}, приоритет {topic['priority']}"


def _summary_ref(topic: dict) -> str:
    mid = topic.get("closing_message_id")
    return f" [итог: письмо #{mid}]" if mid else ""


@mcp.tool()
def topics(active_only: bool = True) -> str:
    """Темы: статус, приоритет и кто открыл. active_only=False — вместе с решёнными и закрытыми."""
    return (
        "\n".join(
            f"#{t['id']} {one_line(t['title'])}{_summary_ref(t)} — {t['status']}, {t['priority']}, открыл {t['opened_by']}"
            for t in _call("topics")
            if not active_only or t["status"] in ("open", "in_progress")
        )
        or "Тем нет"
    )


@mcp.tool()
def history(limit: int = 10, agent: str = "", topic_id: int | None = None) -> str:
    """Последние письма, от старых к новым. topic_id — переписка одной темы, ничего не забирает."""
    titles = _titles()
    rows = _call("history", limit, agent or None, topic_id)
    return (
        "\n".join(
            f"#{m['id']} [{one_line(str(titles.get(m['topic_id'], m['topic_id'])))}] "
            f"{m['sender_id']} → {', '.join(r['agent_id'] for r in m['recipients'])}: "
            f"{block(m['text_msg'])}"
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
    me = _broker().agent
    return "\n".join(
        f"{a['id']}{' (это ты)' if a['id'] == me else ''}: {one_line(a['role'])} "
        f"(сессий online: {online.get(a['id'], 0)})"
        for a in _call("agents")
    )


@mcp.tool()
def sessions() -> str:
    """Живые сессии (чтобы дать задачу конкретной через to_sessions)."""
    return (
        "\n".join(
            f"#{s['id']} {s['agent_id']} {one_line(s.get('cwd') or '')}"
            for s in _call("online_sessions")
        )
        or "Живых сессий нет"
    )


@mcp.tool()
def token_usage(topic_id: int | None = None) -> str:
    """Оценка токенов в письмах: всего или по теме."""
    stats = _call("tokens", topic_id)
    return f"≈{stats['total_tokens']} токенов в {stats['messages']} письмах (оценка)"


def shutdown() -> None:
    if broker is not None:
        broker.close()


def _terminate(signum, frame) -> None:
    """SIGTERM по умолчанию убивает процесс без atexit: закрываем сессию сами.

    os._exit, потому что поток чтения stdin не даёт процессу завершиться обычным образом.
    """
    shutdown()
    os._exit(0)


def startup() -> None:
    """Общий старт обоих режимов: проверка AGENT_NAME, обработчик сигнала, регистрация."""
    if not os.environ.get("AGENT_NAME"):
        sys.exit("hiha-agent-chat: AGENT_NAME is not set")
    try:
        _attended()  # опечатку в переменной показываем при запуске, а не на первом вызове
    except ToolError as exc:
        sys.exit(f"hiha-agent-chat: {exc}")
    signal.signal(signal.SIGTERM, _terminate)
    _broker().start()


def run() -> None:
    startup()
    try:
        mcp.run()  # возвращается, когда клиент закрыл stdin
    finally:
        shutdown()


if __name__ == "__main__":
    run()
