"""Model-provider abstraction.

Workflows ask for JSON that matches a schema. Providers either return it or raise
`ProviderUnavailable`, in which case the workflow degrades to a deterministic,
extractive result (no generated text) instead of failing the user's request.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..config import get_settings

log = logging.getLogger("vidhi.ai")


class ProviderUnavailable(RuntimeError):
    """No usable answer. `usage` is set when the call was made and paid for all the same."""

    def __init__(self, message: str, *, usage: dict[str, Any] | None = None, provider: str = "", model: str = ""):
        super().__init__(message)
        self.usage, self.provider, self.model = usage or {}, provider, model


@dataclass
class LLMResult:
    data: dict[str, Any]
    provider: str
    model: str
    latency_ms: int
    usage: dict[str, Any] = field(default_factory=dict)


class LLMProvider(Protocol):
    name: str
    model: str

    def generate_json(self, *, system: str, user: str, schema: dict, effort: str | None = None) -> LLMResult: ...


class OfflineProvider:
    """No model calls. Always unavailable so workflows use their deterministic path."""

    name = "offline"
    model = "none"

    def generate_json(self, *, system: str, user: str, schema: dict, effort: str | None = None) -> LLMResult:
        raise ProviderUnavailable("AI provider is disabled (VIDHI_LLM_PROVIDER=offline)")


class AnthropicProvider:
    name = "anthropic"

    def __init__(self) -> None:
        import anthropic

        s = get_settings()
        self._anthropic = anthropic
        # Credentials: ANTHROPIC_API_KEY, or an `ant auth login` profile.
        self.client = anthropic.Anthropic(timeout=300.0)
        self.model = s.llm_model
        self.effort = s.llm_effort
        self.fallbacks = s.llm_fallbacks

    def generate_json(self, *, system: str, user: str, schema: dict, effort: str | None = None) -> LLMResult:
        a = self._anthropic
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 16000,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": {"effort": effort or self.effort, "format": {"type": "json_schema", "schema": schema}},
        }
        start = time.monotonic()
        try:
            if self.fallbacks:
                resp = self.client.beta.messages.create(
                    **params, betas=["server-side-fallback-2026-07-01"], fallbacks="default"
                )
            else:
                resp = self.client.messages.create(**params)
        except (a.AuthenticationError, a.PermissionDeniedError) as exc:
            raise ProviderUnavailable(f"AI provider credentials rejected: {exc.message}") from exc
        except a.RateLimitError as exc:
            raise ProviderUnavailable("AI provider rate limited; try again shortly") from exc
        except a.APIStatusError as exc:
            log.warning("anthropic error %s request_id=%s", exc.status_code, getattr(exc, "request_id", None))
            raise ProviderUnavailable(f"AI provider error ({exc.status_code})") from exc
        except a.APIConnectionError as exc:
            raise ProviderUnavailable("AI provider unreachable") from exc
        except a.AnthropicError as exc:  # e.g. no credentials configured
            raise ProviderUnavailable(f"AI provider not configured: {exc}") from exc
        latency = int((time.monotonic() - start) * 1000)

        usage = {
            "input_tokens": resp.usage.input_tokens,
            "output_tokens": resp.usage.output_tokens,
            "request_id": getattr(resp, "_request_id", None),
            "served_by": resp.model,
        }

        def unusable(message: str) -> ProviderUnavailable:
            return ProviderUnavailable(message, usage=usage, provider=self.name, model=resp.model)

        if resp.stop_reason == "refusal":
            raise unusable("The model declined this request")
        if resp.stop_reason == "max_tokens":
            raise unusable("Model output was truncated; narrow the request")
        text = next((b.text for b in resp.content if b.type == "text"), None)
        if text is None:
            raise unusable("Model returned no text output")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise unusable("Model returned invalid JSON") from exc
        return LLMResult(data=data, provider=self.name, model=resp.model, latency_ms=latency, usage=usage)


_provider: LLMProvider | None = None


def get_provider() -> LLMProvider:
    global _provider
    if _provider is None:
        choice = get_settings().llm_provider.lower()
        if choice == "anthropic":
            try:
                _provider = AnthropicProvider()
            except Exception as exc:  # noqa: BLE001
                log.warning("Anthropic provider init failed (%s); using offline mode", exc)
                _provider = OfflineProvider()
        else:
            _provider = OfflineProvider()
    return _provider


def set_provider(p: LLMProvider | None) -> None:
    """Testing hook."""
    global _provider
    _provider = p
