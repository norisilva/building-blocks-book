# Portability Exception - Distributor Terraform Module

Local mode runs on HTTP local transport with zero cloud dependencies. This module provisions AWS SQS, SNS subscription, IAM policy, and CloudWatch alarms.

| Field | Value |
| --- | --- |
| Provider | AWS SQS, SNS, IAM, and CloudWatch |
| Reason | Managed fan-out queue with DLQ and least-privilege target publish policy decouples downstream distribution. |
| Exit Cost | Implement another EventTransportPort adapter and replace this module. No persistent state migration needed. |
