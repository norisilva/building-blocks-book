# ADR-007 Typed Transport Errors and Permanent Rejection

Language - [English](007-typed-transport-errors.md) | [Português (BR)](../../pt-br/adrs/007-typed-transport-errors.md)

## Status

Accepted

## Context

Workers used to decide between retrying and discarding by looking at HTTP status numbers returned by the transport adapter. That leaked a detail of one adapter into `application/`, and the managed broker adapter had no way to reject a message for good, since setting the visibility timeout to zero only redelivers it.

## Decision

- Each messaging block declares in its own `domain/` and `ports/` three errors. `TransportError` is transient, `PermanentTransportError` means the broker refused the content, and `TransportConfigurationError` means the block is misconfigured or lacks permission.
- Application code never branches on HTTP status integers. Adapters do the mapping. Content too large or invalid becomes permanent, throttling, server errors, and network failures become transient, and access denied, missing resource, or validation of the configuration becomes a configuration error that degrades `/health` and is logged.
- A permanent rejection on the managed broker sends the unchanged body to the dead-letter queue of the topic, with the message attribute `rejectionreason`, and then deletes the original message.
- The configuration gains `transport.dlq_urls`, a map from topic to dead-letter queue URL. The loader refuses `backend = "aws_sqs_sns"` when a subscribed topic lacks `queue_urls` or `dlq_urls`.
- The adapter checks the limit of 262144 bytes on the UTF-8 encoded message before publishing and raises the permanent error. A received message whose body is not a JSON object is rejected alone, and the rest of the batch is returned.

## Consequences

- A poison message leaves the queue once instead of looping until the delivery limit, and `dead_lettered` is counted once per message.
- Operators must provide one dead-letter queue URL per subscribed topic. The Terraform modules expose them in the `block_transport_config` output.
- The send to the dead-letter queue and the delete are two calls. A crash between them leaves a copy in both queues, so whoever drains the dead-letter queue must tolerate a repeated message.
- Each block carries its own copy of the three errors, following the zero shared code rule.
