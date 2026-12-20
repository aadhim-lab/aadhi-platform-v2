"""Provider-neutral model gateway.

Adapters: Anthropic (official SDK), OpenAI / OpenAI-compatible and Ollama (OpenAI-compatible
chat completions over HTTP). A tenant's own provider (BYOK) wins over the platform default.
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


def complete(db: Session | None, tenant_id: str | None, system: str, prompt: str,
             max_tokens: int = 16000, effort: str = "medium") -> Completion:
    cfg = resolve_provider(db, tenant_id)
    if cfg.provider == "anthropic":
        return _anthropic(cfg, system, prompt, max_tokens, effort)
    if cfg.provider in ("openai", "ollama", "openai_compatible"):
        return _openai_compatible(cfg, system, prompt, max_tokens)
    raise ModelUnavailable(f"Unsupported provider {cfg.provider}")


def test_provider(cfg: ProviderConfig) -> Completion:
    sys_ = "Reply with the single word OK."
    if cfg.provider == "anthropic":
        return _anthropic(cfg, sys_, "ping", 64, "low")
    return _openai_compatible(cfg, sys_, "ping", 16)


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
