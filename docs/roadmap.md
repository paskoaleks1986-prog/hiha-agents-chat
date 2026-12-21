# Roadmap

The roadmap is deliberately incremental. It does not imply that every possible feature will be built.

1. Foundation: package, config, CLI, health endpoint.
2. Domain and SQLite storage: agents, sessions, messages, deliveries.
3. Registry: register, heartbeat, unregister, lease expiry.
4. Messaging: send, inbox retrieval, direct and group routing.
5. Delivery: claim, ACK/NACK, retry, expiry and dead-letter state.
6. MCP transport and Claude Code integration.
7. Wake-up manager and runtime-specific wake-up adapter.
8. Minimal diagnostics and documentation.

Deferred unless justified: dashboard, distributed deployment, Celery, Redis, RabbitMQ, Kafka, advanced scheduling and workflow orchestration.
