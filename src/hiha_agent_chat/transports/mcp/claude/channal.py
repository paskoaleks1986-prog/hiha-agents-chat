"""Адаптер под Claude Code: те же инструменты плюс «звонок» о новом письме."""

import anyio
import query
from mcp.server.runner import serve_loop
from mcp.server.stdio import stdio_server
from mcp.shared.message import SessionMessage
from mcp_types import JSONRPCNotification
from transports.mcp.server import NAME, mcp, start

ready = anyio.Event()  # клиент подключился и спросил список инструментов


async def mark_ready(ctx, call_next):
    if ctx.method == "tools/list":
        ready.set()
    return await call_next(ctx)


async def ring(write) -> None:
    await ready.wait()
    last = 0
    while True:
        unread = await anyio.to_thread.run_sync(query.newest_unread, NAME)
        if unread and unread[0] > last:
            last, sender = unread
            await write.send(
                SessionMessage(
                    JSONRPCNotification(
                        jsonrpc="2.0",
                        method="notifications/claude/channel",
                        params={"content": f"Новое письмо от {sender}", "meta": {"sender": sender}},
                    )
                )
            )
        await anyio.sleep(2)


async def main() -> None:
    server = mcp._lowlevel_server  # публичного доступа к нему в SDK нет
    options = server.create_initialization_options(
        experimental_capabilities={"claude/channel": {}}
    )  # это и делает его channel
    mcp.middleware.append(mark_ready)
    async with stdio_server() as (read, write):
        async with anyio.create_task_group() as tg:
            tg.start_soon(ring, write)
            # serve_loop знает только старый handshake: на новом channel не работает
            await serve_loop(server, read, write, lifespan_state={}, init_options=options)
            tg.cancel_scope.cancel()


if __name__ == "__main__":
    start()
    anyio.run(main)
