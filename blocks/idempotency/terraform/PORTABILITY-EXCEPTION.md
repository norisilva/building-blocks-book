# Portability Exception - Idempotency Terraform Module

Local mode runs on SQLite or in-memory storage with zero cloud dependencies. This Terraform module provisions AWS resources and records the portability tradeoff.

| Field | Value |
| --- | --- |
| Provider | AWS DynamoDB, IAM, and CloudWatch |
| Reason | Native TTL and conditional writes eliminate cleanup cron jobs and database server operations. |
| Exit Cost | Implement a new KeyRepository outbound adapter behind four methods and replace this module. Keys expire naturally with zero data migration. |

The optional `DynamoDbKeyRepository` adapter in `idempotency/adapters/outbound/aws_dynamodb_store.py` connects directly to the table provisioned by this module.
