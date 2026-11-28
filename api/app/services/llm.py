from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, Protocol, TypeVar, cast
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, ValidationError

from app.core.config import PROVIDER_PRESETS, Settings
from app.schemas.facts import LLMUsage

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
UsageCallback = Callable[[LLMUsage], None]
_MAX_HTTP_RETRIES = 5
_MAX_RETRY_WAIT_SECONDS = 60.0
_THINKING_STATE = threading.local()


@contextmanager
def disable_thinking_scope(enabled: bool) -> Iterator[None]:
    """Temporarily disable model thinking/reasoning mode on the current thread."""
    previous = getattr(_THINKING_STATE, "disabled", False)
    _THINKING_STATE.disabled = enabled
    try:
        yield
    finally:
        _THINKING_STATE.disabled = previous


def _is_thinking_disabled() -> bool:
    return bool(getattr(_THINKING_STATE, "disabled", False))


class _LLMHTTPError(RuntimeError):
    def __init__(self, code: int, reason: Any, body: str) -> None:
        self.code = code
        self.reason = reason
        self.body = body
        super().__init__(f"LLM HTTP {code} request failed: {reason} - {body[:300]}")


class OutputTokenRateLimiter:
    """Simple sliding-window limiter for output tokens per minute."""

    def __init__(self, max_per_minute: int) -> None:
        self.max_per_minute = max_per_minute
        self._events: deque[tuple[float, int]] = deque()
        self._lock = threading.Lock()

    def acquire(self, estimated_tokens: int) -> None:
        need = min(max(1, estimated_tokens), self.max_per_minute)
        while True:
            with self._lock:
                now = time.monotonic()
                while self._events and now - self._events[0][0] >= 60.0:
                    self._events.popleft()
                used = sum(tokens for _, tokens in self._events)
                if used + need <= self.max_per_minute or not self._events:
                    return
                wait = 60.0 - (now - self._events[0][0]) + 0.05
            time.sleep(max(0.05, wait))

    def record(self, tokens: int) -> None:
        if tokens <= 0:
            return
        with self._lock:
            self._events.append((time.monotonic(), tokens))


def _retry_delay(attempt: int, retry_after: str | None, err_text: str) -> float:
    if retry_after:
        try:
            return max(0.1, float(retry_after.strip()) + 0.1)
        except ValueError:
            pass
    match = re.search(r"try again in\s+(\d+(?:\.\d+)?)\s*(ms|s|seconds?)?", err_text, flags=re.IGNORECASE)
    if match:
        value = float(match.group(1))
        unit = (match.group(2) or "s").lower()
        if unit == "ms":
            value /= 1000.0
        return max(0.1, value + 0.1)
    return min(60.0, float(2**attempt))


def _urlopen_json_with_retry(request: Request, timeout: int, provider_label: str) -> dict[str, Any]:
    for attempt in range(_MAX_HTTP_RETRIES + 1):
        try:
            with urlopen(request, timeout=timeout) as response:
                return cast(dict[str, Any], json.loads(response.read()))
        except HTTPError as exc:
            err_text = ""
            try:
                err_text = exc.read().decode("utf-8", errors="ignore")
            except Exception:
                pass
            if (exc.code == 429 or 500 <= exc.code < 600) and attempt < _MAX_HTTP_RETRIES:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                delay = _retry_delay(attempt, retry_after, err_text)
                if delay > _MAX_RETRY_WAIT_SECONDS:
                    raise _LLMHTTPError(exc.code, exc.reason, err_text) from exc
                logger.warning(
                    "%s HTTP %s; retrying in %.2fs (%d/%d)",
                    provider_label,
                    exc.code,
                    delay,
                    attempt + 1,
                    _MAX_HTTP_RETRIES,
                )
                time.sleep(delay)
                continue
            raise _LLMHTTPError(exc.code, exc.reason, err_text) from exc
        except (URLError, TimeoutError) as exc:
            raise RuntimeError(f"{provider_label} request connection failed: {exc}") from exc
    raise RuntimeError(f"{provider_label} request exhausted retries.")


def extract_json_payload(raw: str) -> str:
    """Extract clean JSON string from raw model text, stripping markdown blocks or conversational noise."""
    cleaned = raw.strip()
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned, flags=re.IGNORECASE)
    if fenced:
        return fenced.group(1).strip()

    first_brace = cleaned.find("{")
    last_brace = cleaned.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        return cleaned[first_brace : last_brace + 1].strip()

    return cleaned


class LLMClient(Protocol):
    def complete_json(self, system: str, prompt: str, schema: type[T], max_tokens: int | None = None) -> T: ...


def _record_usage(
    settings: Settings,
    input_tokens: int,
    output_tokens: int,
    token_cap: int,
    rate_limiter: OutputTokenRateLimiter | None,
    usage_callback: UsageCallback | None,
    latency_seconds: float = 0.0,
) -> None:
    if rate_limiter is not None:
        rate_limiter.record(output_tokens or token_cap)
    cost = (
        Decimal(input_tokens) * settings.llm_input_usd_per_million
        + Decimal(output_tokens) * settings.llm_output_usd_per_million
    ) / Decimal(1_000_000)
    if usage_callback:
        usage_callback(
            LLMUsage(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost,
                latency_seconds=latency_seconds,
            )
        )


def _complete_json_with_retries[T: BaseModel](
    schema: type[T],
    prompt: str,
    *,
    send_request: Callable[[str], str],
    error_prefix: str,
) -> T:
    schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False, separators=(",", ":"))
    current_prompt = f"Return one compact JSON object matching this schema:\n{schema_json}\n\n{prompt}"
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            content = send_request(current_prompt)
            extracted = extract_json_payload(content)
            return schema.model_validate_json(extracted)
        except (json.JSONDecodeError, ValidationError, KeyError, ValueError) as exc:
            last_error = exc
            if attempt == 2:
                break
            current_prompt += (
                "\n\nYour previous response was invalid. Return ONLY valid JSON matching the schema. "
                f"Validation error: {str(exc)[:1200]}"
            )
    raise ValueError(f"{error_prefix} after 2 retries: {last_error}")


class OpenAICompatibleLLMClient:
    """Universal client for any OpenAI-compatible API (OpenAI, Gemini, Groq, Ollama, vLLM, OpenRouter, DeepSeek, etc.)."""

    def __init__(
        self,
        settings: Settings,
        usage_callback: UsageCallback | None = None,
        rate_limiter: OutputTokenRateLimiter | None = None,
    ) -> None:
        self.settings = settings
        self.usage_callback = usage_callback
        self.rate_limiter = rate_limiter
        self.supports_response_format = True
        self.supports_reasoning_effort = True

    def complete_json(self, system: str, prompt: str, schema: type[T], max_tokens: int | None = None) -> T:
        api_base = self.settings.llm_api_base.rstrip("/")
        endpoint = api_base if api_base.endswith("/chat/completions") else f"{api_base}/chat/completions"

        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "User-Agent": "Prism/1.0 (AuditEngine; +https://github.com/)",
        }
        if self.settings.llm_api_key:
            if self.settings.llm_provider.lower() == "azure":
                headers["api-key"] = self.settings.llm_api_key
            else:
                headers["Authorization"] = f"Bearer {self.settings.llm_api_key}"

        timeout = getattr(self.settings, "llm_timeout_seconds", 90)
        token_cap = min(max_tokens, self.settings.llm_max_output_tokens) if max_tokens is not None else self.settings.llm_max_output_tokens

        def send_request(current_prompt: str) -> str:
            req_started = time.perf_counter()
            while True:
                body: dict[str, Any] = {
                    "model": self.settings.llm_model,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": current_prompt},
                    ],
                    "max_tokens": token_cap,
                }
                if self.supports_response_format:
                    body["response_format"] = {"type": "json_object"}
                if self.supports_reasoning_effort and _is_thinking_disabled():
                    body["reasoning_effort"] = "none"

                request = Request(endpoint, data=json.dumps(body).encode(), headers=headers, method="POST")
                if self.rate_limiter is not None:
                    self.rate_limiter.acquire(token_cap)
                try:
                    payload = _urlopen_json_with_retry(request, timeout, "LLM")
                    break
                except _LLMHTTPError as exc:
                    err_lower = exc.body.lower()
                    if exc.code == 400 and self.supports_response_format and "response_format" in err_lower:
                        self.supports_response_format = False
                        continue
                    if exc.code == 400 and self.supports_reasoning_effort and "reasoning" in err_lower:
                        self.supports_reasoning_effort = False
                        continue
                    raise

            usage = payload.get("usage", {})
            _record_usage(
                self.settings,
                int(usage.get("prompt_tokens", 0)),
                int(usage.get("completion_tokens", 0)),
                token_cap,
                self.rate_limiter,
                self.usage_callback,
                latency_seconds=round(time.perf_counter() - req_started, 3),
            )
            choices = payload.get("choices", [])
            if not choices:
                raise ValueError(f"Provider returned no choices in response: {payload}")
            content = choices[0]["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("The provider returned an empty or non-string message content.")
            return content

        return _complete_json_with_retries(
            schema,
            prompt,
            send_request=send_request,
            error_prefix="LLM returned invalid JSON",
        )


class AnthropicLLMClient:
    """Client for Anthropic Claude native Messages API."""

    def __init__(
        self,
        settings: Settings,
        usage_callback: UsageCallback | None = None,
        rate_limiter: OutputTokenRateLimiter | None = None,
    ) -> None:
        self.settings = settings
        self.usage_callback = usage_callback
        self.rate_limiter = rate_limiter

    def complete_json(self, system: str, prompt: str, schema: type[T], max_tokens: int | None = None) -> T:
        api_base = (self.settings.llm_api_base or "https://api.anthropic.com/v1").rstrip("/")
        endpoint = api_base if api_base.endswith("/messages") else f"{api_base}/messages"

        headers: dict[str, str] = {
            "x-api-key": self.settings.llm_api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
            "User-Agent": "Prism/1.0 (AuditEngine; +https://github.com/)",
        }

        timeout = getattr(self.settings, "llm_timeout_seconds", 90)
        token_cap = min(max_tokens, self.settings.llm_max_output_tokens) if max_tokens is not None else self.settings.llm_max_output_tokens

        def send_request(current_prompt: str) -> str:
            req_started = time.perf_counter()
            body = {
                "model": self.settings.llm_model,
                "system": system,
                "messages": [{"role": "user", "content": current_prompt}],
                "max_tokens": token_cap,
            }
            request = Request(endpoint, data=json.dumps(body).encode(), headers=headers, method="POST")
            if self.rate_limiter is not None:
                self.rate_limiter.acquire(token_cap)
            payload = _urlopen_json_with_retry(request, timeout, "Anthropic")

            usage = payload.get("usage", {})
            _record_usage(
                self.settings,
                int(usage.get("input_tokens", 0)),
                int(usage.get("output_tokens", 0)),
                token_cap,
                self.rate_limiter,
                self.usage_callback,
                latency_seconds=round(time.perf_counter() - req_started, 3),
            )
            content_blocks = payload.get("content", [])
            text_parts = [b.get("text", "") for b in content_blocks if b.get("type") == "text"]
            content = "".join(text_parts).strip()
            if not content:
                raise ValueError("Anthropic returned an empty response body.")
            return content

        return _complete_json_with_retries(
            schema,
            prompt,
            send_request=send_request,
            error_prefix="Anthropic LLM returned invalid JSON",
        )


class FakeLLMClient:
    """Deterministic test client; each call consumes one canned response."""

    def __init__(
        self,
        responses: Sequence[dict[str, Any] | BaseModel | str] = (),
        handler: Callable[[str, type[BaseModel]], dict[str, Any] | BaseModel | str] | None = None,
    ) -> None:
        self.responses = list(responses)
        self.handler = handler
        self.calls = 0

    def complete_json(self, system: str, prompt: str, schema: type[T], max_tokens: int | None = None) -> T:
        del system, max_tokens
        self.calls += 1
        last_error: Exception | None = None
        for _attempt in range(3):
            if self.responses:
                value: dict[str, Any] | BaseModel | str = self.responses.pop(0)
            elif self.handler is not None:
                value = self.handler(prompt, schema)
            else:
                value = {"facts": []} if schema.__name__ == "FactExtractionResponse" else {"judgments": []}
            if isinstance(value, Exception):
                raise value
            if isinstance(value, BaseModel):
                value = value.model_dump(mode="json")
            try:
                if isinstance(value, str):
                    extracted = extract_json_payload(value)
                    return schema.model_validate_json(extracted)
                return schema.model_validate(value)
            except (ValueError, ValidationError) as exc:
                last_error = exc
        raise ValueError(f"Fake LLM returned invalid JSON after 2 retries: {last_error}")


def build_llm_client(
    settings: Settings,
    usage_callback: UsageCallback | None = None,
    rate_limiter: OutputTokenRateLimiter | None = None,
) -> LLMClient:
    """Build the appropriate LLM client based on the provider in settings."""
    provider = settings.llm_provider.lower().strip()
    limiter = rate_limiter
    if limiter is None and settings.llm_max_output_tokens_per_min and settings.llm_max_output_tokens_per_min > 0:
        limiter = OutputTokenRateLimiter(settings.llm_max_output_tokens_per_min)

    # 1. Deterministic test clients
    if provider in ("fake", "mock", "test"):
        return FakeLLMClient([])

    # 2. Anthropic native client
    if provider in ("anthropic", "claude"):
        if not settings.llm_api_key:
            if "CI" in os.environ or "PYTEST_CURRENT_TEST" in os.environ:
                logger.warning("No ANTHROPIC_API_KEY found in CI/Test environment; falling back to FakeLLMClient.")
                return FakeLLMClient([])
            raise ValueError(
                "API key required for Anthropic. Set ANTHROPIC_API_KEY or LLM_API_KEY in your environment."
            )
        return AnthropicLLMClient(settings, usage_callback, rate_limiter=limiter)

    # 3. All OpenAI-compatible clients (OpenAI, Gemini, Groq, Ollama, Local, vLLM, OpenRouter, DeepSeek, etc.)
    preset = PROVIDER_PRESETS.get(provider, {})
    requires_key = preset.get("requires_key", True)

    if requires_key and not settings.llm_api_key:
        if "CI" in os.environ or "PYTEST_CURRENT_TEST" in os.environ:
            logger.warning("No LLM API key found in CI/Test environment; falling back to FakeLLMClient.")
            return FakeLLMClient([])
        raise ValueError(
            f"No API key found for LLM_PROVIDER='{settings.llm_provider}'.\n"
            "Configure one of the following in your environment or .env file:\n"
            "  - OpenAI:       export OPENAI_API_KEY=sk-... (or LLM_API_KEY=...)\n"
            "  - Gemini:       export GEMINI_API_KEY=AIza... (or GOOGLE_API_KEY=...)\n"
            "  - Anthropic:    export ANTHROPIC_API_KEY=sk-ant-...\n"
            "  - Groq:         export GROQ_API_KEY=gsk_...\n"
            "  - OpenRouter:   export OPENROUTER_API_KEY=sk-or-...\n"
            "  - DeepSeek:     export DEEPSEEK_API_KEY=sk-...\n"
            "  - Ollama/Local: export LLM_PROVIDER=ollama (no API key required!)\n"
            "  - Custom URL:   export LLM_API_BASE=http://localhost:8000/v1 LLM_PROVIDER=local\n"
            "  - Tests/Mock:   export LLM_PROVIDER=fake"
        )

    return OpenAICompatibleLLMClient(settings, usage_callback, rate_limiter=limiter)
