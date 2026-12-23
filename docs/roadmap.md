# Roadmap

The roadmap is deliberately incremental. It does not imply that every possible feature will be built.

1. Foundation: package, config, CLI, health endpoint. **Done.**
2. Domain and SQLite storage: agents, sessions, messages, recipients. **Done** (per-recipient `Delivery` with ACK state is stage 5).
3. Registry: register, heartbeat, unregister, lease expiry. **Done** (HTTP + CLI; expiry is manual, no worker yet).
4. Messaging: send, inbox retrieval, direct and group routing.
5. Delivery: claim, ACK/NACK, retry, expiry and dead-letter state.
6. MCP transport and Claude Code integration.
7. Wake-up manager and runtime-specific wake-up adapter.
8. Minimal diagnostics and documentation.

Deferred unless justified: dashboard, distributed deployment, Celery, Redis, RabbitMQ, Kafka, advanced scheduling and workflow orchestration.

## Settings

Implemented: `registry.heartbeat_interval_seconds` (30), `registry.session_lease_seconds` (120) — `HIHA_REGISTRY__...`.

## Planned settings (not implemented yet)

Target values carried over from the removed `config.yaml`. Add each one to `AppSettings` (env: `HIHA_<GROUP>__<NAME>`) only when the feature using it is implemented.

| Group | Setting | Target default |
|---|---|---|
| agents | offline_message_retention_seconds | 604800 (7 days) |
| messaging | default_delivery_mode | direct |
| messaging | ack_timeout_seconds | 60 |
| messaging | max_retries | 5 |
| messaging | retry.strategy / initial_delay_seconds / max_delay_seconds | exponential / 2 / 120 |
| routing | group_mode | fanout |
| routing | pool_mode | round_robin |
| wakeup | enabled / default_delay_seconds / coalesce | true / 60 / true |
| logging | level / format | INFO / console |
