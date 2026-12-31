# Portability Exception - Ingestion Terraform Module

Local mode consumes the HTTP local transport with zero cloud dependencies. This Terraform module provisions AWS SQS, SNS, IAM, and CloudWatch resources.

| Field | Value |
| --- | --- |
| Provider | AWS SQS, SNS, IAM, and CloudWatch |
| Reason | Managed queues with per-topic redrive policies, DLQs, and SNS filter policies avoid self-hosted broker operations. |
| Exit Cost | Implement another EventTransportPort adapter and replace this Terraform module. Drain in-flight queues during cutover. |

The optional `AwsSqsSnsTransport` adapter in `ingestion/adapters/outbound/aws_sqs_transport.py` connects directly to the queues and topics wired by this module.
