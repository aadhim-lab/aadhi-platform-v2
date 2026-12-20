# ADR 0003: PR-first publishing (Mode A)

**Status:** Accepted

**Context.** The PRD forbids publishing unreviewed changes to protected branches.

**Decision.** ASF writes only to branches prefixed `asf/` through the GitHub Git Data API and opens a pull request whose body carries the evidence summary. Merging is a human action.

**Consequences.** Customer branch protection and review rules stay authoritative. Direct-push modes can be added later behind explicit policy.
