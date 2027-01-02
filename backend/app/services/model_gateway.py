"""Provider-neutral model gateway.

Adapters: Anthropic (official SDK), OpenAI / OpenAI-compatible chat completions, and Ollama's native
chat API (so the context window and JSON mode can be set). Routing for agent work is local-first:
when ``ASF_LOCAL_MODEL_URL`` is set, the role's local open-weight model is tried first, then the
tenant's own provider (BYOK), then the platform default. Output that fails to parse moves on to the
next provider in the chain.
When no provider is configured, ``ModelUnavailable`` is raised and callers must fall back to a
deterministic engine and label the output as such - never fabricate model output.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ModelProvider, Tenant
from ..security import decrypt_secret

# USD per 1M tokens (input, output). Used for metering estimates; reconcile with provider invoices.
PRICING: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-fable-5-2": (8.0, 40.0),
}
DEFAULT_MODELS = {"anthropic": "claude-opus-5-5", "openai": "gpt-4.1", "ollama": "qwen2.5-coder:7b"}


class ModelUnavailable(RuntimeError):
    pass


class ModelError(RuntimeError):
    pass


@dataclass
class ProviderConfig:
    provider: str
    model: str
    api_key: str
    base_url: str
    source: str  # tenant | platform
    num_thread: int = 0  # Ollama only: CPU threads for this server (0 = Ollama's default)


@dataclass
class Completion:
    text: str
    model: str
    provider: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    latency_ms: int


def resolve_provider(db: Session | None, tenant_id: str | None) -> ProviderConfig:
    if db is not None and tenant_id:
        mp = db.scalars(
            select(ModelProvider).where(ModelProvider.tenant_id == tenant_id, ModelProvider.is_default.is_(True))
        ).first()
        if mp:
            if mp.base_url:
                from ..netguard import UnsafeTarget, check_url, private_targets_allowed

                try:
                    check_url(mp.base_url, private_targets_allowed(db, tenant_id))
                except UnsafeTarget as e:
                    raise ModelUnavailable(f"Model endpoint not allowed: {e}") from e
            return ProviderConfig(mp.provider, mp.model, decrypt_secret(mp.api_key_enc), mp.base_url, "tenant")
    s = get_settings()
    if s.model_provider and s.model_provider != "none":
        tenant = db.get(Tenant, tenant_id) if db is not None and tenant_id else None
        if tenant is not None and tenant.plan == "trial":
            raise ModelUnavailable("Trial organisations use their own model key. Add one under Integrations → AI model providers.")
        return ProviderConfig(
            s.model_provider, s.model_name or DEFAULT_MODELS.get(s.model_provider, ""), s.model_api_key,
            s.model_base_url, "platform",
        )
    raise ModelUnavailable("No model provider is configured. Add one under Integrations → AI model providers.")


ROLES = ("code", "review", "general")


def local_providers(role: str) -> list[ProviderConfig]:
    """Local servers for a role, in order: the role's own server, then the shared one as its backup."""
    s = get_settings()
    role = role if role in ROLES else "general"
    model = {"code": s.local_model_code, "review": s.local_model_review}.get(role, s.local_model_general)
    if not model:
        return []
    out = []
    for url in dict.fromkeys([s.local_url(role), s.local_model_url]):
        if url:
            # threads matched to that server's CPU cap: the role's own setting only for the role's own server
            own = url != s.local_model_url
            threads = s.local_threads(role) if own else s.local_model_threads
            out.append(ProviderConfig("ollama", model, "", url, "local", num_thread=threads))
    return out


def local_provider(role: str) -> ProviderConfig | None:
    found = local_providers(role)
    return found[0] if found else None


def platform_fallbacks() -> list[ProviderConfig]:
    """Secondary platform providers after the primary one: OpenAI, then DeepSeek."""
    s = get_settings()
    out: list[ProviderConfig] = []
    if s.openai_api_key:
        out.append(ProviderConfig("openai", s.openai_model, s.openai_api_key, "", "platform"))
    if s.deepseek_api_key:
        out.append(ProviderConfig("openai_compatible", s.deepseek_model, s.deepseek_api_key, s.deepseek_base_url, "platform"))
    return out


def resolve_chain(db: Session | None, tenant_id: str | None, role: str = "general") -> list[ProviderConfig]:
    """Providers in order: local model for the role, tenant BYOK or platform primary, then platform fallbacks."""
    chain: list[ProviderConfig] = []
    locals_ = local_providers(role)
    local = locals_[0] if locals_ else None
    local_first = role in {r.strip() for r in get_settings().local_model_roles.split(",") if r.strip()}
    if local and local_first:
        chain.extend(locals_)
    remote: ProviderConfig | None = None
    try:
        remote = resolve_provider(db, tenant_id)
    except ModelUnavailable:
        if not local:
            raise
    tenant = db.get(Tenant, tenant_id) if db is not None and tenant_id else None
    is_trial = tenant is not None and tenant.plan == "trial"
    candidates = ([remote] if remote else []) + ([] if is_trial else platform_fallbacks())
    if local and not local_first:
        candidates.extend(locals_)
    for c in candidates:
        if not any(x.provider == c.provider and x.model == c.model and x.base_url == c.base_url for x in chain):
            chain.append(c)
    if not chain:
        raise ModelUnavailable("No model provider is configured. Add one under Integrations → AI model providers.")
    return chain


def estimate_cost(model: str, tokens_in: int, tokens_out: int) -> float:
    pin, pout = PRICING.get(model, (0.0, 0.0))
    return round(tokens_in / 1e6 * pin + tokens_out / 1e6 * pout, 6)


def _anthropic(cfg: ProviderConfig, system: str, prompt: str, max_tokens: int, effort: str) -> Completion:
    import anthropic

    client = anthropic.Anthropic(api_key=cfg.api_key, base_url=cfg.base_url or None, timeout=600.0)
    t0 = time.monotonic()
    try:
        with client.messages.stream(
            model=cfg.model,
            max_tokens=max_tokens,
            system=system,
            output_config={"effort": effort},
            messages=[{"role": "user", "content": prompt}],
        ) as stream:
            msg = stream.get_final_message()
    except anthropic.AuthenticationError as e:
        raise ModelError("Model provider rejected the API key") from e
    except anthropic.RateLimitError as e:
        raise ModelError("Model provider rate limit reached") from e
    except anthropic.APIStatusError as e:
        raise ModelError(f"Model provider error {e.status_code}") from e
    except anthropic.APIConnectionError as e:
        raise ModelError("Model provider unreachable") from e
    if msg.stop_reason == "refusal":
        raise ModelError("The model declined this task")
    text = "".join(b.text for b in msg.content if b.type == "text")
    ti, to = msg.usage.input_tokens, msg.usage.output_tokens
    return Completion(text, cfg.model, "anthropic", ti, to, estimate_cost(cfg.model, ti, to),
                      int((time.monotonic() - t0) * 1000))


def _openai_compatible(cfg: ProviderConfig, system: str, prompt: str, max_tokens: int) -> Completion:
    base = cfg.base_url.rstrip("/") or ("https://api.openai.com/v1" if cfg.provider == "openai" else "http://ollama:11434/v1")
    if cfg.provider == "ollama" and not base.endswith("/v1"):
        base += "/v1"
    headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
    body = {
        "model": cfg.model,
        "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
    }
    t0 = time.monotonic()
    try:
        r = httpx.post(f"{base}/chat/completions", json=body, headers=headers, timeout=900)
    except httpx.HTTPError as e:
        raise ModelError("Model provider unreachable") from e
    if r.status_code >= 400:
        raise ModelError(f"Model provider error {r.status_code}")
    data = r.json()
    text = data["choices"][0]["message"].get("content") or ""
    usage = data.get("usage") or {}
    ti, to = int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
    return Completion(text, cfg.model, cfg.provider, ti, to, estimate_cost(cfg.model, ti, to),
                      int((time.monotonic() - t0) * 1000))


def _ollama(cfg: ProviderConfig, system: str, prompt: str, max_tokens: int, json_mode: bool) -> Completion:
    s = get_settings()
    base = (cfg.base_url or "http://ollama:11434").rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    body: dict = {
        "model": cfg.model,
        "stream": False,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "options": {"num_ctx": s.local_model_context, "num_predict": _output_budget(system + prompt, max_tokens),
                    "temperature": 0.2},
        "keep_alive": "30m",
    }
    if cfg.num_thread > 0:
        body["options"]["num_thread"] = cfg.num_thread
    if json_mode:
        body["format"] = "json"
    if cfg.model.startswith("qwen3:"):
        body["think"] = False  # hybrid-reasoning model: answer directly, JSON only
    headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
    t0 = time.monotonic()
    try:
        r = httpx.post(f"{base}/api/chat", json=body, headers=headers, timeout=s.local_model_timeout_seconds)
    except httpx.TimeoutException as e:
        raise ModelError(f"Local model {cfg.model} timed out after {s.local_model_timeout_seconds // 60} min") from e
    except httpx.HTTPError as e:
        raise ModelError("Local model server unreachable") from e
    if r.status_code == 404:
        raise ModelError(f"Local model {cfg.model} is not installed")
    if r.status_code >= 400:
        raise ModelError(f"Local model error {r.status_code}")
    data = r.json()
    text = (data.get("message") or {}).get("content") or ""
    ti, to = int(data.get("prompt_eval_count") or 0), int(data.get("eval_count") or 0)
    if data.get("done_reason") == "length":
        raise ModelError(f"Local model {cfg.model} ran out of output tokens")
    return Completion(text, cfg.model, "ollama", ti, to, 0.0, int((time.monotonic() - t0) * 1000))


def estimate_tokens(text: str) -> int:
    return len(text) // 3 + 1  # conservative for code-heavy prompts


def _output_budget(prompt: str, max_tokens: int) -> int:
    room = get_settings().local_model_context - estimate_tokens(prompt) - 256
    return max(2048, min(max_tokens, room))


def _call(cfg: ProviderConfig, system: str, prompt: str, max_tokens: int, effort: str, json_mode: bool = False) -> Completion:
    if cfg.provider == "anthropic":
        return _anthropic(cfg, system, prompt, max_tokens, effort)
    if cfg.provider == "ollama":
        return _ollama(cfg, system, prompt, max_tokens, json_mode)
    if cfg.provider in ("openai", "openai_compatible"):
        return _openai_compatible(cfg, system, prompt, max_tokens)
    raise ModelUnavailable(f"Unsupported provider {cfg.provider}")


def complete(db: Session | None, tenant_id: str | None, system: str, prompt: str,
             max_tokens: int = 16000, effort: str = "medium") -> Completion:
    return _call(resolve_provider(db, tenant_id), system, prompt, max_tokens, effort)


@dataclass
class JsonCompletion:
    data: dict
    completion: Completion
    source: str
    attempts: list[str]  # "<provider>/<model>: <error>" for providers that were skipped


def complete_json(db: Session | None, tenant_id: str | None, system: str, prompt: str, role: str = "general",
                  max_tokens: int = 16000, effort: str = "medium") -> JsonCompletion:
    """Run the provider chain until one returns a valid JSON object."""
    chain = resolve_chain(db, tenant_id, role)
    attempts: list[str] = []
    last: Exception | None = None
    s = get_settings()
    too_big = estimate_tokens(system + prompt) > int(s.local_model_context * 0.8)
    for idx, cfg in enumerate(chain):
        if cfg.source == "local" and too_big and idx < len(chain) - 1:
            attempts.append(f"{cfg.provider}/{cfg.model}: prompt too large for the local context window")
            continue
        tries = max(1, s.local_model_attempts) if cfg.source == "local" else 1
        p = prompt
        for i in range(tries):
            try:
                out = _call(cfg, system, p, max_tokens, effort, json_mode=True)
                return JsonCompletion(parse_json(out.text), out, cfg.source, attempts)
            except (ModelError, ModelUnavailable) as e:
                attempts.append(f"{cfg.provider}/{cfg.model} (try {i + 1}): {e}")
                last = e
                if any(w in str(e) for w in ("unreachable", "not installed", "timed out")):
                    break  # retrying the same local server will not help
                p = (prompt + "\n\nYour previous answer could not be used (" + str(e) + "). Reply again with ONLY the "
                     "complete JSON object described above: no prose, no markdown fences, no truncation.")
    if isinstance(last, ModelUnavailable):
        raise last
    raise ModelError("; ".join(attempts) or "No model provider available")


def test_provider(cfg: ProviderConfig) -> Completion:
    sys_ = "Reply with the single word OK."
    return _call(cfg, sys_, "ping", 64 if cfg.provider == "anthropic" else 16, "low")


def local_status() -> dict:
    """Which local models are configured and installed (best effort, never raises)."""
    s = get_settings()
    roles = {"code": s.local_model_code, "review": s.local_model_review, "general": s.local_model_general}
    if not s.local_models_enabled:
        return {"enabled": False, "roles": roles, "installed": []}
    installed: set[str] = set()
    reachable = True
    for url in sorted({s.local_url(r) for r in ROLES} - {""}):  # one server per role is allowed
        try:
            r = httpx.get(f"{url.rstrip('/')}/api/tags", timeout=5)
            installed |= {m.get("name", "") for m in r.json().get("models", [])}
        except Exception:  # noqa: BLE001
            reachable = False
    return {"enabled": True, "reachable": reachable, "roles": roles, "installed": sorted(installed)}


_FENCE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.S)


def parse_json(text: str) -> dict:
    """Parse a JSON object from model output, tolerating a fenced block or surrounding prose."""
    text = text.strip()
    for candidate in (text, *(m.group(1) for m in _FENCE.finditer(text))):
        try:
            val = json.loads(candidate)
            if isinstance(val, dict):
                return val
        except json.JSONDecodeError:
            pass
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            pass
    raise ModelError("Model output was not valid JSON")


def check_local_models() -> list[dict]:
    """Load each role's local model at the production context size and time a short answer.

    Reports load time, decode speed (tokens/s) and the memory Ollama reports for the loaded model, per server.
    Used by the platform admin model check; it does not touch tenant data.
    """
    s = get_settings()
    out = []
    for role in ROLES:
        for cfg in local_providers(role):
            base = cfg.base_url.rstrip("/").removesuffix("/v1")
            row = {"role": role, "model": cfg.model, "server": base, "num_thread": cfg.num_thread or "default"}
            opts = {"num_ctx": s.local_model_context, "num_predict": 48, "temperature": 0}
            if cfg.num_thread > 0:
                opts["num_thread"] = cfg.num_thread
            try:
                r = httpx.post(f"{base}/api/generate", timeout=1800, json={
                    "model": cfg.model, "stream": False, "keep_alive": "5m", "options": opts,
                    "prompt": "Write one sentence about reliable software delivery." + (" /no_think" if cfg.model.startswith("qwen3:") else "")})
                r.raise_for_status()
                d = r.json()
                ev, dur = d.get("eval_count", 0), d.get("eval_duration", 0) or 1
                row.update(ok=True, load_seconds=round(d.get("load_duration", 0) / 1e9, 1),
                           tokens_per_second=round(ev / (dur / 1e9), 2), answer=d.get("response", "")[:160])
                ps = httpx.get(f"{base}/api/ps", timeout=10).json().get("models", [])
                m = next((x for x in ps if x.get("name") == cfg.model or x.get("model") == cfg.model), None)
                if m:
                    row["memory_gb"] = round(m.get("size", 0) / 1024**3, 1)
            except Exception as e:  # noqa: BLE001
                row.update(ok=False, error=f"{type(e).__name__}: {str(e)[:200]}")
            out.append(row)
    return out
