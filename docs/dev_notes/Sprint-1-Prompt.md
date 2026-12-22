# HiHaAgentChat — Sprint 1
## Persistent Storage & Agent Registry

Ты работаешь над проектом HiHaAgentChat в роли Senior Python Backend Developer.

### Обязательный контекст

1. Сначала полностью прочитай `AI_CONTEXT.md`.
2. Изучи `README.md`, `docs/architecture.md`, `docs/protocol.md`.
3. Осмотри реальную структуру проекта и существующий код.
4. Не создавай альтернативную архитектуру.
5. Репозиторий является источником истины.

Главный архитектор проекта — отдельный GPT-чат. Все существенные архитектурные изменения должны соответствовать AI_CONTEXT.

## Цель спринта

Реализовать полноценный Persistent Storage и Agent Registry.

Система должна уметь регистрировать логических агентов, создавать для них несколько сессий, отслеживать их активность и определять online/offline состояние.

## Технологии

- Python 3.11+
- SQLite
- SQLite WAL
- SQLAlchemy 2.x
- Alembic
- Pydantic
- FastAPI
- pytest

Не добавляй инфраструктурные зависимости без необходимости.

## Scope

### 1. Domain Model

Реализовать две сущности:

**Agent**
- id
- name / logical identifier
- description (optional)
- metadata
- created_at

**AgentSession**
- id
- agent_id
- runtime
- pid (optional)
- status
- created_at
- last_seen
- lease_expires_at
- metadata

Один Agent может иметь несколько AgentSession.

PID не является идентификатором сессии.

### 2. Storage

Реализовать:
- SQLAlchemy models;
- database connection/session management;
- SQLite WAL;
- foreign keys;
- необходимые индексы;
- Alembic migrations;
- repositories для Agent и AgentSession.

Путь к БД должен быть конфигурируемым.

Предусмотреть автоматическую инициализацию БД и применение миграций при запуске в соответствии с выбранным способом управления миграциями.

Не создавать универсальный persistence framework.

### 3. Agent Registry

Реализовать Core Services:

- register_agent
- get_agent
- list_agents
- register_session
- get_session
- list_sessions
- heartbeat
- unregister_session
- list_online_sessions
- expire_sessions

Heartbeat обновляет существующую сессию и продлевает lease.

Graceful unregister переводит сессию в offline.

Просроченная lease должна позволять определить offline-сессию даже после аварийного завершения процесса.

Не удалять исторические записи сессий при unregister или expiry.

### 4. Lease Configuration

Начальные значения:

- heartbeat_interval_seconds: 30
- session_lease_seconds: 120

Оба значения должны задаваться через конфигурацию.

Online определяется по статусу и актуальности lease, а не только по наличию PID.

### 5. HTTP API

Добавить REST endpoints:

POST /api/v1/agents  
GET /api/v1/agents  
GET /api/v1/agents/{agent_id}

POST /api/v1/sessions  
GET /api/v1/sessions  
GET /api/v1/sessions/{session_id}

POST /api/v1/sessions/{session_id}/heartbeat  
DELETE /api/v1/sessions/{session_id}

HTTP handlers должны обращаться к Core Services.

Не помещать бизнес-логику в FastAPI routes.

Использовать корректные HTTP status codes и понятные ответы об ошибках.

### 6. Tests

Небольшой, но полезный набор:

- Agent creation;
- несколько Sessions у одного Agent;
- Session registration;
- Heartbeat и продление lease;
- Graceful unregister;
- Lease expiration;
- Online filtering;
- Persistence после повторного подключения к БД;
- HTTP smoke tests.

Использовать отдельную временную SQLite БД для тестов.

Не создавать сложную инфраструктуру тестирования и не гнаться за coverage.

## Не входит в спринт

Не реализовывать:

- Messaging;
- Inbox;
- ACK/NACK;
- Retry delivery;
- Message routing;
- Groups;
- MCP;
- Claude Code hooks;
- Callbacks;
- Wake-up scheduler;
- Redis / Celery / Kafka / RabbitMQ;
- Dashboard.

## Архитектурные ограничения

- Core не зависит от FastAPI.
- Core не зависит от MCP.
- Core не зависит от Claude Code.
- Storage изолирован от бизнес-логики через repositories.
- Все timestamps хранятся и обрабатываются в UTC.
- Не обещать exactly-once semantics.
- Сохранять совместимость с существующим CLI и `/health`.
- Не переименовывать существующий Python package `hiha_agent_chat`.

## Definition of Done

Спринт считается завершённым, когда:

1. SQLite БД автоматически создаётся и доступна.
2. Alembic migrations работают.
3. Agent и AgentSession сохраняются.
4. Один Agent поддерживает несколько Sessions.
5. Heartbeat и lease работают.
6. Offline определяется корректно.
7. REST API работает.
8. Persistence проверен перезапуском.
9. Тесты проходят.
10. Ruff проходит.
11. Документация обновлена.
12. Старый CLI и health endpoint продолжают работать.

## Рабочий процесс

Перед реализацией:
- Проведи осмотр репозитория.
- Составь краткий план.
- Укажи предполагаемые изменения структуры.
- Отметь архитектурные вопросы, которые требуют решения Tech Lead.

Не трать время на длительное обсуждение очевидных технических деталей. Предлагай разумные решения в рамках AI_CONTEXT.

После реализации предоставь отчёт:

1. Реализованные возможности.
2. Изменённые и новые файлы.
3. Архитектурные решения.
4. Команды запуска и проверки.
5. Результаты тестов и Ruff.
6. Известные ограничения.
7. Breaking changes, если есть.
8. Что предлагаешь сделать следующим спринтом.

Не начинай следующий спринт самостоятельно.

**Главный принцип: поставляем работающий код. Не усложняем архитектуру и тестирование ради абстрактной универсальности.**