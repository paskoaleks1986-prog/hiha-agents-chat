# AgentBus Protocol — initial concepts

Exact schemas and protocol versioning will be defined before the first public transport API is considered stable.

## Concepts

- `agent_id`: logical agent identity.
- `session_id`: identity of one running session, issued by the broker on registration (integer). Used in heartbeat/unregister, in `/api/v1/sessions/{session_id}` and as the foreign key in messages and recipients.
- `runtime_session_id`: optional id of the session inside the external runtime (e.g. Claude Code). Stored, never interpreted by the broker.
- `pid`: process metadata only; it does not decide whether a session is online.
- `message_id`: stable message identity.
- `delivery_id`: identity of one recipient delivery.
- `correlation_id`: links request/response or related messages.
- `idempotency_key`: helps consumers safely handle redelivery.

## Session lifecycle (implemented)

- An agent may have several sessions at once. Sessions are never deleted; unregister and expiry keep the record.
- `online` = stored status `online` AND `lease_expires_at` in the future. The API returns the effective `status`: a session whose lease has expired is reported `offline` even if `expire_sessions` has not run yet (`online` is the same fact as a boolean).
- Heartbeat extends the lease of a live session. For an offline or expired session it returns 409; the client registers a new session.
- Defaults: `heartbeat_interval_seconds=30`, `session_lease_seconds=120` (`HIHA_REGISTRY__*`).
- Timestamps are UTC (`...Z`). Errors: `{"detail": "..."}` with 404 (unknown agent/session), 409 (session offline/expired), 422 (invalid body).
- No authentication yet (localhost bind by default).

## Delivery semantics (planned)

The intended baseline is at-least-once delivery. Consumers should be idempotent. Do not claim exactly-once processing.

A message and its deliveries are separate records. Fan-out creates one delivery per recipient. A recipient ACK must not complete another recipient's delivery.

## Open design items

- Exact ACK semantics: received vs processed.
- Message expiry and retention policy.
- Group membership snapshot timing.
- Routing to logical agent vs a particular session.
- Retry ownership and dead-letter requeue policy.
- Authentication boundary, even for localhost.
