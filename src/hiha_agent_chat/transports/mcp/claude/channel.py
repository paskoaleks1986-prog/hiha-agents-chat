"""Адаптер под Claude Code: те же инструменты плюс «звонок» о новой почте.

Звонок строится на long-poll брокера (/wait): процесс ждёт письма у брокера, а брокер при этом
считает сессию живой. Колбэк-сервер для Claude Code не нужен.
"""

import os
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


def new_mail_text(pending: list[dict], titles: dict[int, str]) -> str:
    topics = ", ".join(
        f"{titles.get(p['topic_id'], p['topic_id'])} — {p['count']}" for p in pending
    )
    return f"Новая почта: {topics}. Вызови inbox."


async def mark_ready(ctx, call_next):
    if ctx.method == "tools/list":
        ready.set()
    return await call_next(ctx)


async def ring(write) -> None:
    await ready.wait()
    last: list[dict] | None = None
    while True:
        try:
            broker = server_mcp._broker()
            pending = await anyio.to_thread.run_sync(broker.wait)
            if pending and pending != last:
                titles = {
                    t["id"]: t["title"] for t in await anyio.to_thread.run_sync(broker.topics)
                }
                await write.send(
                    SessionMessage(
                        JSONRPCNotification(
                            jsonrpc="2.0",
                            method="notifications/claude/channel",
                            params={
                                "content": new_mail_text(pending, titles),
                                "meta": {"pending": pending},
                            },
                        )
                    )
                )
            last = pending
            await anyio.sleep(REPEAT_SECONDS)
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
    if not os.environ.get("AGENT_NAME"):
        sys.exit("hiha-agent-chat: AGENT_NAME is not set")
    anyio.run(main)


if __name__ == "__main__":
    run()
