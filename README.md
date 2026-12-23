# HiHaAgentChat

**A lightweight local message broker for independent AI-agent sessions.**

HiHaAgentChat provides a shared communication layer for multiple agent sessions (initially Claude Code): agent/session registration, direct and group messaging, durable per-recipient delivery, acknowledgements, retries and wake-up requests.

HiHaAgentChat is communication infrastructure. It is **not** an AI workflow engine and does not orchestrate an agent's reasoning.

**Status (Sprint 1):** the Agent Registry is implemented — agents, multiple sessions per agent, heartbeat with a lease, graceful unregister and lease expiry — on SQLite (WAL) with Alembic migrations. It is available over HTTP (`/api/v1`) and the CLI (`agent`, `session`). Also present: a local web monitor, `log`/`user` CLI commands and `/health`. Delivery (ACK/retry), wake-up and the MCP transport are planned, not finished. Details: [docs/architecture.md](docs/architecture.md).

The database is created automatically on `server start` (default file `~/.hiha-agent-chat/db_hiha.db`, override with `HIHA_STORAGE__PATH`; a relative path is resolved from the current directory).

## Architecture at a glance

| Component | Responsibility |
|---|---|
| Core | Broker, routing, registry, delivery and wake-up business logic |
| Models | Domain entities and API schemas |
| Storage | SQLite persistence and repositories |
| Transports | HTTP, MCP and optional local IPC interfaces |
| Workers | Retry, lease expiry, wake-up and cleanup loops |
| Adapters | Runtime-specific integration, initially Claude Code |
| Claude Code integration | Plugin files, hooks, skills and scripts installed into a project |

Key concepts:

- **Agent** — logical identity/role, e.g. `researcher`.
- **Session** — one running instance of an agent. One agent may have multiple sessions.
- **Process** — operating-system process associated with a session; PID is metadata, not a durable identity.
- **Message** — one message body and its metadata.
- **Delivery** — one recipient's delivery state for a message. Fan-out creates multiple deliveries.
- **Wake-up** — a request for a runtime adapter to check an inbox; separate from the message itself.

The initial deployment is a single local service using SQLite (WAL) and asyncio. External brokers are deliberately out of scope until real requirements justify them.

## Development roadmap

The roadmap is intentionally selective. It is not a workflow engine implementation plan.

1. **Foundation** — package, configuration, CLI, logging and health endpoint.
2. **Storage and domain model** — SQLite schema, repositories, agents, sessions, messages and deliveries.
3. **Registry and messaging** — register/heartbeat/unregister, direct messaging, inbox retrieval.
4. **Routing and delivery** — groups, fan-out, ACK/NACK, retry limits and dead-letter state.
5. **MCP transport** — expose the stable broker API to Claude Code sessions.
6. **Claude Code adapter** — project integration, lifecycle hooks and inbox checks.
7. **Wake-up support** — scheduling/coalescing and runtime-specific notification experiments.
8. **Operational polish** — diagnostics, documentation and only the tests needed to protect core behaviour.

Dashboard, distributed deployment, Kafka/RabbitMQ, Celery and advanced scheduling are not initial milestones.

## Requirements

- Python 3.11+
- pip

## Quick start

```bash
git clone <repository-url>
cd hiha-agent-chat

python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -e ".[dev]"

cp .env.example .env

hiha_agent_chat --help
hiha_agent_chat server start
```

The initial service listens on `127.0.0.1:8765` by default.

```bash
curl http://127.0.0.1:8765/health
```

Alternative entry point:

```bash
python -m hiha_agent_chat --help
```

Run tests and lint:

```bash
pytest
ruff check .
ruff format --check .
```

## Configuration

Settings are read from environment variables and the `.env` file (see `.env.example`, every variable is commented there). Prefix `HIHA_`, nesting via `__`.

- `HIHA_SERVER__HOST`, `HIHA_SERVER__PORT` — HTTP server bind address.
- `HIHA_STORAGE__BACKEND`, `HIHA_STORAGE__PATH`, `HIHA_STORAGE__WAL` — database.
- `HIHA_REGISTRY__HEARTBEAT_INTERVAL_SECONDS` (30), `HIHA_REGISTRY__SESSION_LEASE_SECONDS` (120) — session lease.
- `HIHA_SECRET_KEY` — signs monitor session cookies.

Priority: real environment > `.env` > defaults in code.

## Project files

- `AI_CONTEXT.md` — mandatory development context and rules for GPT-assisted work.
- `docs/architecture.md` — architecture boundaries and design notes.
- `docs/protocol.md` — initial protocol concepts.
- `docs/roadmap.md` — scoped implementation plan.
- `LICENSE` — MIT License.

## Design principles

- Keep Core independent from MCP and Claude Code.
- Prefer one process and SQLite before adding infrastructure.
- Separate logical agents, sessions and OS processes.
- Separate messages from per-recipient deliveries.
- Design for at-least-once delivery; use idempotency rather than claiming exactly-once execution.
- Keep tests focused on critical behaviour. Code is the product; tests are a safety net.

## License

MIT. See [LICENSE](LICENSE).

---

# HiHaAgentChat (Русский)

**Лёгкий локальный брокер сообщений для независимых сессий AI-агентов.**

HiHaAgentChat предоставляет общий коммуникационный слой для нескольких сессий агентов (первоначально Claude Code): регистрацию агентов и сессий, личные и групповые сообщения, надёжную доставку каждому получателю, подтверждения, повторы и запросы на пробуждение.

HiHaAgentChat — инфраструктура коммуникации. Это **не AI-workflow engine** и он не управляет рассуждениями агентов.

**Статус (Sprint 1):** реализован Agent Registry — агенты, несколько сессий на агента, heartbeat с lease, graceful unregister и истечение lease — на SQLite (WAL) с миграциями Alembic. Доступен по HTTP (`/api/v1`) и через CLI (`agent`, `session`). Есть также локальный веб-монитор, команды `log` и `user` и `/health`. Доставка (ACK/retry), wake-up и MCP-транспорт запланированы, но не готовы. Подробности: [docs/architecture.md](docs/architecture.md).

БД создаётся автоматически при `server start` (по умолчанию файл `~/.hiha-agent-chat/db_hiha.db`, переопределяется `HIHA_STORAGE__PATH`; относительный путь считается от текущей папки).

## Архитектура кратко

| Компонент | Ответственность |
|---|---|
| Core | Брокер, маршрутизация, registry, доставка и wake-up |
| Models | Доменные сущности и API-схемы |
| Storage | SQLite, persistence и repositories |
| Transports | HTTP, MCP и опциональный локальный IPC |
| Workers | Retry, истечение lease, wake-up и cleanup |
| Adapters | Интеграция с конкретными runtime, сначала Claude Code |
| Claude Code integration | Plugin-файлы, hooks, skills и скрипты для проекта |

Основные понятия:

- **Agent** — логическая роль/идентичность, например `researcher`.
- **Session** — конкретный запущенный экземпляр агента. У одного агента может быть несколько сессий.
- **Process** — процесс ОС, связанный с сессией; PID — метаданные, а не постоянный ID.
- **Message** — сообщение и его метаданные.
- **Delivery** — состояние доставки конкретному получателю. Fan-out создаёт несколько deliveries.
- **Wake-up** — запрос адаптеру runtime проверить inbox. Это отдельная сущность, не само сообщение.

Первоначальный вариант развёртывания — один локальный сервис на SQLite (WAL) и asyncio. Внешние брокеры не входят в начальный scope и появятся только при наличии реальной потребности.

## Этапы разработки

План намеренно ограничен. Это не план создания workflow engine.

1. **Основа** — пакет, конфигурация, CLI, логирование и health endpoint.
2. **Storage и доменная модель** — SQLite-схема, repositories, агенты, сессии, сообщения и доставки.
3. **Registry и messaging** — register/heartbeat/unregister, direct messaging, получение inbox.
4. **Routing и delivery** — группы, fan-out, ACK/NACK, лимиты retry и dead-letter.
5. **MCP transport** — предоставление стабильного API брокера сессиям Claude Code.
6. **Claude Code adapter** — интеграция проекта, lifecycle hooks и проверка inbox.
7. **Wake-up** — планирование, coalescing и эксперименты с уведомлениями конкретного runtime.
8. **Эксплуатационная готовность** — диагностика, документация и только необходимые тесты для защиты критичной логики.

Dashboard, распределённый запуск, Celery, Redis, RabbitMQ, Kafka и сложное планирование не входят в первые этапы.

## Требования и быстрый запуск

Нужны Python 3.11+ и pip.

```bash
git clone <repository-url>
cd hiha-agent-chat

python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -e ".[dev]"

cp .env.example .env

hiha_agent_chat --help
hiha_agent_chat server start
```

По умолчанию сервис слушает `127.0.0.1:8765`.

Проверка:

```bash
curl http://127.0.0.1:8765/health
```

Альтернативная точка входа: `python -m hiha_agent_chat`.

Тесты и линтер:

```bash
pytest
ruff check .
ruff format --check .
```

## Лицензия

MIT. См. [LICENSE](LICENSE).
