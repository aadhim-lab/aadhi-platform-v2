# ADR 0006: Local-first open-weight models with key fallback

## Status
Accepted

## Context
The owner wants agent work to run on local open-weight models first, keeping hosted models (the organisation's or platform's key) as a fallback. The production host is CPU-only (8 vCPU, 32 GB RAM).

## Decision
- An `ollama` service runs inside the ASF stack. Three role models are configured: code (`qwen3-coder:30b`, mixture-of-experts so CPU decoding is practical), review (`devstral-small-2:24b`, a different family so review is independent of the author) and general (`qwen3:14b`).
- `model_gateway.complete_json` walks a chain: local model for the role, then tenant BYOK, then platform default. A provider is skipped on transport errors, missing model, token exhaustion or invalid JSON.
- Ollama is called through its native `/api/chat` API so the context window (`num_ctx`, 32k) and JSON mode can be set; the OpenAI-compatible endpoint cannot set the context size.
- Trial organisations may use the local models (no token cost); the paid platform key stays reserved for non-trial organisations.

## Consequences
- No token spend for work the local models complete; hosted keys are used only when needed.
- Local models are slower on CPU and less capable than frontier hosted models on large or subtle tasks; the independent review, QA and release gates still apply, and failures fall back automatically.
