# ADR 0002: PostgreSQL leases for durable orchestration

**Status:** Accepted

**Context.** Agent tasks are long-running, can fail, and must survive redeploys. Options were a workflow engine (Temporal), a broker (Celery/RabbitMQ) or the database itself.

**Decision.** Tasks are claimed with `SELECT … FOR UPDATE SKIP LOCKED` and a time-bound lease with heartbeat. Checkpoints and background jobs are tables. Redis only carries wake-up signals.

**Consequences.** One source of truth, no extra stateful infrastructure, crash recovery by lease expiry. Throughput is bounded by Postgres, which is ample for agent workloads. Revisit if task volume exceeds thousands per minute.
