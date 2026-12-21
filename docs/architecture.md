# Architecture

## Current state

The repository is an initial scaffold. Implemented runtime behaviour: a minimal FastAPI liveness endpoint and CLI server start command.

## Target shape

```text
Agent runtimes
  | MCP / HTTP / local IPC
  v
Transports
  v
Core application services
  |-- Agent registry
  |-- Message broker and router
  |-- Delivery manager (ACK/NACK/retry)
  |-- Wake-up manager
  v
Repositories
  v
SQLite (WAL)
```

Workers execute bounded background maintenance (retry due deliveries, expire leases, process wake-up requests and cleanup). They call the same core services and must not contain a second implementation of business rules.

## Boundaries

- Core does not depend on MCP or Claude Code.
- Transport handlers validate/translate requests and call application services.
- Storage is behind repositories/interfaces where that boundary provides real value.
- Runtime adapters own runtime-specific wake-up capabilities.
- One local process is the initial deployment target.
