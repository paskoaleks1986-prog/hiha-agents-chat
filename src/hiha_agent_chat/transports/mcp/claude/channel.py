"""Адаптер под Claude Code: те же инструменты плюс «звонок» о новой почте.

Звонок строится на long-poll брокера (/wait): процесс ждёт письма у брокера, а брокер при этом
считает сессию живой. Колбэк-сервер для Claude Code не нужен.
"""

import sys

import anyio
from mcp.server.runner import serve_loop
from mcp.server.stdio import stdio_server
from mcp.shared.message import SessionMessage
from mcp_types import JSONRPCNotification

from hiha_agent_chat.transports.mcp import server_mcp

ready = anyio.Event()  # клиент подключился и спросил список инструментов
RETRY_SECONDS = 5  # пауза, если брокер недоступен
REPEAT_SECONDS = 2  # пауза между опросами; то же самое состояние очереди повторно не объявляем
MAX_REPEAT_SECONDS = 10  # до неё пауза растёт, пока ждут одни и те же письма
TOPICS_SHOWN = 5  # столько тем называем в событии, остальные числом


def _newest_first(pending: list[dict]) -> list[dict]:
    """Тема с самым новым письмом первой: она не должна пропасть за пределом TOPICS_SHOWN."""
    return sorted(pending, key=lambda p: p.get("last_message_id", 0), reverse=True)


def new_mail_text(pending: list[dict]) -> str:
    """Только номера тем. Название темы пишет другой агент, а текст события канала модель
    принимает за просьбу пользователя; название агент получит из inbox как данные инструмента.
    """
    letters = sum(p["count"] for p in pending)
    topics = _newest_first(pending)
    shown = ", ".join(f"#{p['topic_id']}" for p in topics[:TOPICS_SHOWN])
    if len(topics) > TOPICS_SHOWN:
        shown += f" and {len(topics) - TOPICS_SHOWN} more"
    return (
        f"New mail: {letters} message{'' if letters == 1 else 's'} "
        f"in topic{'' if len(topics) == 1 else 's'} {shown}. Call inbox."
    )


def new_mail_meta(pending: list[dict]) -> dict[str, str]:
    """Claude Code принимает в meta только строки, а ключи — из букв, цифр и подчёркивания."""
    return {
        "letters": str(sum(p["count"] for p in pending)),
        "topic_ids": ",".join(str(p["topic_id"]) for p in _newest_first(pending)[:TOPICS_SHOWN]),
    }


async def mark_ready(ctx, call_next):
    if ctx.method == "tools/list":
        ready.set()
    return await call_next(ctx)


async def ring(write) -> None:
    await ready.wait()
    last: list[dict] | None = None
    pause = REPEAT_SECONDS
    while True:
        try:
            broker = server_mcp._broker()
            # abandon_on_cancel: при выходе не ждём конца long-poll (до 30 с)
            pending = await anyio.to_thread.run_sync(broker.wait, abandon_on_cancel=True)
            if pending and pending != last:
                await write.send(
                    SessionMessage(
                        JSONRPCNotification(
                            jsonrpc="2.0",
                            method="notifications/claude/channel",
                            params={
                                "content": new_mail_text(pending),
                                "meta": new_mail_meta(pending),
                            },
                        )
                    )
                )
            # пауза растёт, только пока ждут одни и те же письма: брокер отдаёт их сразу, и опрос
            # был бы пустой тратой. После пустого ответа пауза короткая, иначе новое письмо ждало бы
            unchanged = bool(pending) and pending == last
            pause = min(pause * 2, MAX_REPEAT_SECONDS) if unchanged else REPEAT_SECONDS
            last = pending
            await anyio.sleep(pause)
        except Exception as exc:  # stdout занят протоколом, пишем в stderr
            print(f"hiha-agent-chat channel: {exc}", file=sys.stderr, flush=True)
            await anyio.sleep(RETRY_SECONDS)


async def main() -> None:
    server = server_mcp.mcp._lowlevel_server  # публичного доступа к нему в SDK нет
    options = server.create_initialization_options(
        experimental_capabilities={"claude/channel": {}}
    )  # это и делает его channel
    server_mcp.mcp.middleware.append(mark_ready)
    async with stdio_server() as (read, write):
        async with anyio.create_task_group() as tg:
            tg.start_soon(ring, write)
            # serve_loop знает только старый handshake: на новом channel не работает
            await serve_loop(server, read, write, lifespan_state={}, init_options=options)
            tg.cancel_scope.cancel()


def run() -> None:
    server_mcp.startup()
    try:
        anyio.run(main)
    finally:
        server_mcp.shutdown()


if __name__ == "__main__":
    run()
