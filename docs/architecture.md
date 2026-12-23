# Architecture

## Current state (Sprint 1)

Implemented: Agent Registry (agents, sessions, heartbeat, lease expiry) behind HTTP `/api/v1` and the CLI; SQLite (WAL) with Alembic; a local web monitor; `/health`. The database is created and migrated on application startup (FastAPI lifespan) and by `hiha_agent_chat db create`.

Not implemented yet: delivery (ACK/NACK/retry), wake-up, workers (lease expiry is called manually: `session expire` / `core.registry.expire_sessions`), a working MCP transport (it still imports the removed `query` module).

## Layout

```text
src/hiha_agent_chat/
  main.py            FastAPI app: lifespan (init_db), monitor, /api/v1, /health
  monitor.py         local web monitor (login, log), templates/
  cli/               argparse: server, db, log, user (commands.py), agent/session (registry.py)
  config/            AppSettings (pydantic-settings, env prefix HIHA_), get_settings()
  clock.py           utcnow() / as_utc() / to_local()
  core/registry.py   registry business logic (no SQL, no HTTP)
  db/                engines (sync+async, SQLite PRAGMA), init/drop/check, Alembic wrapper
  models/            SQLAlchemy ORM models and enums
  schemas/           Pydantic contracts (registry, cli)
  storage/           migrations/, repositories/ (all SQL)
  transports/http/   REST routes (registry.py)
  transports/mcp/    MCP server (broken, not wired)
```

## Flow

```text
HTTP /api/v1 | CLI agent/session
  -> core.registry            (rules: lease, online, errors)
  -> storage.repositories     (SQL)
  -> SQLite (WAL)
```

The log, monitor and chat repositories (`chat`, `user`) are called by the CLI and the monitor directly; a core service for messaging will appear with the messaging stage.

## Boundaries

- Core does not depend on MCP, HTTP or Claude Code. Routes only translate HTTP to core calls and map errors (`NotFound` -> 404, `SessionExpired` -> 409).
- Models do not read configuration; the engine and services get it through `get_settings()`.
- One local process is the deployment target. Workers, when added, call the same core services.

## Time

Timestamps are UTC. In the database they are stored as naive UTC (SQLite has no time zone); `clock.utcnow()` is the only source. API responses carry an explicit UTC offset (`...Z`). The CLI and the monitor show local time (`clock.to_local`).

## Database location

Default `~/.hiha-agent-chat/db_hiha.db` (+ `-wal`, `-shm`). `HIHA_STORAGE__PATH` overrides it; a relative path is resolved from the current working directory, and `.env` is also read from there. The engine, Alembic and `db check` all use `get_settings().storage.resolved_path`.
