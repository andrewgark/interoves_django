# Worker queues and current runtimes

This is the canonical map for production worker queues. When another document
mentions a different runtime, queue, or deployment path, verify it against
this file and the live AWS resources before changing production.

## Current production map

| Worker | Current runtime | Queue | DLQ | CloudWatch log group | Message types |
|---|---|---|---|---|---|
| identity | ECS service `interoves-identity-ecs` (Fargate Spot) | `interoves-identity` | `interoves-identity-dlq` | `/interoves/workers/identity` | `anonymous.merge`, `anonymous.merge_reconcile`, `account.merge` |
| background | ECS service `interoves-background-ecs` (Fargate Spot) | `interoves-background` | `interoves-background-dlq` | `/interoves/workers/background` | `difficulty.refresh`, `difficulty.minute.refresh` (alias `difficulty.censorly.refresh`), `difficulty.health_check`, `projection.reconcile`, `projection.refresh` |
| integrations | ECS service `interoves-integrations-ecs` (Fargate Spot) | `interoves-integrations` | `interoves-integrations-dlq` | `/interoves/workers/integrations` | `telegram.announcements`, `telegram.admin_report`, `telegram.admin_alert`, `telegram.user_notice`, `instagram.token_refresh`, `social.publish`, `social.regenerate_image` |
| recheck | ECS service `interoves-recheck-ecs` (Fargate Spot) | `interoves-recheck` | `interoves-recheck-dlq` | `/interoves/workers/recheck` | `word_salad.recheck` |

The existing one-minute `difficulty.minute.refresh` schedule also runs the due
YooKassa Club renewal scan in the background handler. That scan is gated by
`YOOKASSA_RECURRING_ENABLED` and has a separate Redis lease; it does not need a
second EventBridge schedule. Tribute renewals are provider-managed and reach the
site through `renewed_subscription` webhooks.

The background ECS worker also drains the transactional YooKassa recurring
payment admin-alert outbox before polling SQS. Delivery intents share the
payment transaction and retry publication to the integrations queue.

The identity queue URL in production is:

```text
https://sqs.eu-central-1.amazonaws.com/916000456640/interoves-identity
```

All four ECS services are currently the active consumers, normally at desired
count `1`, all on Fargate Spot (the `normal` deploy profile); the `game-day`
profile moves a worker to Fargate On-Demand. The old Elastic Beanstalk worker
environments are legacy/compatibility state and must not be re-enabled against
the same queues.

## Rollout order and permanent failures

Deploy a worker before the web starts sending it a new message type or admin
alert name. As a safety net, `run_admin_alert_live` delivers an unknown alert
that carries `payload.text` as a plain admin message instead of failing it.

Handlers answer 200 for failures a retry cannot fix, so they never reach the
DLQ: stored salad data that does not parse (`InvalidSaladTask`) returns
`invalid_task` from `daily_statistics.refresh` and from recheck (the item is
failed at once), and sends one `task_data_invalid` admin alert per task group
and hour. Fixing the task in the console starts a new refresh or recheck job.

## Where the contract lives

- `games/ops/workers/contract.py` — worker names, queue names, endpoints and message types;
- `scripts/deploy_ecs_worker.sh` — resolves `interoves-<worker>` and passes its URL;
- `infra/ecs/worker-service.yaml` — injects `QueueUrl` as `WORKER_QUEUE_URL` and,
  for identity, `ANONYMOUS_MERGE_SQS_QUEUE_URL`;
- `games/club/merge/events.py` — publishes identity merge events;
- `games/ops/telegram/bot/alerts.py` — publishes safe web-originated
  Telegram admin alerts to the integrations queue. Alert subtypes include
  `word_salad_submission`, `site_error`, `club_subscription_attempt_failed`,
  `club_subscription_state`, `club_renewal_failed`, and
  `censorly_word_report` (the worker computes the Censorly pair diagnostic,
  stores it on the report and then notifies; see `games/puzzles/censorly/article/reports.py`),
  and `censorly_article_audit` (the matching audit of one article with the
  Jev judge, a few minutes long, so the poller extends the message's
  visibility while it runs; queued by the support console button and, at
  22:00 MSK for tomorrow's article, by the background minute tick, because
  the integrations task role may not publish to its own queue; the report
  carries «норм / чинить» buttons per pair group, `czaudit:*` callbacks store
  the decision in `CensorlyAuditGroup`; see
  `games/puzzles/censorly/article/audit.py`);
- `games.models` — durable merge state in `AccountMergeJob`,
  `AnonymousMergeJob`, and `AnonymousMergeReconcileItem`.

ECS worker deployment is plan-only unless `--apply` is passed. An apply must
include `--desired-count` explicitly so a missing argument cannot scale a live
consumer to zero. For example, a normal recheck release at one task is:

```bash
./scripts/deploy_ecs_worker.sh recheck "$IMAGE_URI" \
  --profile normal --desired-count 1 --apply
```

The SQS message is transport state, not the full merge queue history. For
history and retries, query the two database tables; for delivery failures,
inspect the queue and DLQ; for execution timing and exceptions, inspect the
worker log group.

## Read-only checks

Use the `ai-bot` wrapper and the production region:

```bash
./scripts/aws_with_role.sh aws sqs get-queue-attributes \
  --region eu-central-1 \
  --queue-url https://sqs.eu-central-1.amazonaws.com/916000456640/interoves-identity \
  --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible ApproximateNumberOfMessagesDelayed

./scripts/aws_with_role.sh aws ecs describe-services \
  --region eu-central-1 \
  --cluster interoves-workers \
  --services interoves-identity-ecs
```

For merge state, use the read-only Django ORM through the RDS tunnel. Do not
use the legacy EB queue name or a local database to decide whether a production
merge is pending.

## Legacy note

`infra/elasticbeanstalk/future/identity-worker/README.md` describes the former
EB identity worker. It is retained for migration history, but it is not the
canonical runtime document. New agents should start here, then verify the live
ECS service and SQS attributes.
