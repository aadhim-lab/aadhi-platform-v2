# ADR 0004: No simulated agent output

**Status:** Accepted

**Context.** The PRD says never present mock data as production data and never claim tests passed without evidence.

**Decision.** When no model provider is configured, tasks block with an explicit message. Quality evidence is labelled by kind (static analysis, screenshot, scan); test execution is not claimed until a sandbox runs it.

**Consequences.** A fresh install does nothing useful until a model key is added, which is intentional and stated in the UI and README.
