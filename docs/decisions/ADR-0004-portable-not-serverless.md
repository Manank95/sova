# ADR-0004: Portable containers, not AWS-native serverless (for now)

**Status:** accepted (2026-08-15)

Considered: CDK-managed EventBridge + Lambda + Bedrock from day one.
Chosen: Docker Compose + in-process scheduler + Ollama, with ports (ADR-0001)
keeping the AWS mapping open.

Reasons: research agent runs are long-lived/stateful (bad fit for Lambda
limits); local dev/debug speed; $0 budget (RDS/Bedrock/Fargate all bill);
the "runs on any system" requirement. When managed infra is wanted, a CDK
package deploys these same containers to ECS/Fargate, EventBridge implements
SchedulerPort, and Bedrock implements LLMProvider — deployment target, not
rewrite. Bedrock must use a personal AWS account, never work credentials.
