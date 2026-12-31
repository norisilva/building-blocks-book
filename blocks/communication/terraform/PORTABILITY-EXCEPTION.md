# Portability Exception - Communication Terraform Module

Local mode runs on HTTP local transport with zero cloud dependencies. This module provisions AWS SQS, SNS subscription, IAM policy, and CloudWatch alarms.

| Field | Value |
| --- | --- |
| Provider | AWS SQS, SNS, IAM, and CloudWatch |
| Reason | Managed fan-out queue with DLQ isolates notification rendering bursts from product decision flows. |
| Exit Cost | Implement another EventTransportPort adapter and replace this module. Templates remain portable text files. |
