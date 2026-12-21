# AgentBus Protocol — initial concepts

Exact schemas and protocol versioning will be defined before the first public transport API is considered stable.

## Concepts

- `agent_id`: logical agent identity.
- `session_id`: unique running session identity.
- `message_id`: stable message identity.
- `delivery_id`: identity of one recipient delivery.
- `correlation_id`: links request/response or related messages.
- `idempotency_key`: helps consumers safely handle redelivery.

## Delivery semantics

The intended baseline is at-least-once delivery. Consumers should be idempotent. Do not claim exactly-once processing.

A message and its deliveries are separate records. Fan-out creates one delivery per recipient. A recipient ACK must not complete another recipient's delivery.

## Open design items

- Exact ACK semantics: received vs processed.
- Message expiry and retention policy.
- Group membership snapshot timing.
- Routing to logical agent vs a particular session.
- Retry ownership and dead-letter requeue policy.
- Authentication boundary, even for localhost.
