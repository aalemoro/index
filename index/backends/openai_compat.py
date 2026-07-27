"""Backends speaking the OpenAI chat-completions protocol.

NVIDIA NIM, together with most other hosted inference providers, exposes an
OpenAI-compatible ``/chat/completions`` endpoint, so one client covers all of
them and switching provider is a command-line flag rather than a rewrite. That
matters for replication: a reviewer who does not have an NVIDIA key can re-run
the same schema against a different endpoint and compare.

Structured output is negotiated rather than assumed. Providers differ in which
of ``response_format: json_schema``, ``response_format: json_object`` and
NVIDIA's ``nvext.guided_json`` they accept, and a rejected request returns an
unhelpful 400. The client tries them in decreasing order of strictness, caches
whichever the endpoint accepted, and falls back to prompt-only JSON.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional

from .base import Backend, BackendError, BackendInfo, Completion, RateLimited

__all__ = ["OpenAICompatBackend", "NIMBackend", "NIM_BASE_URL", "RECOMMENDED_MODELS"]

NIM_BASE_URL = "https://integrate.api.nvidia.com/v1"

# Models on build.nvidia.com that behave well on long-context, JSON-constrained
# extraction. Availability changes over time -- `index models` lists what the
# endpoint actually offers today, and the manifest records what was used.
RECOMMENDED_MODELS = {
    "nvidia/llama-3.3-nemotron-super-49b-v1": "strong default; long context, reliable JSON",
    "meta/llama-3.3-70b-instruct": "widely replicated baseline, good for robustness checks",
    "qwen/qwen2.5-7b-instruct": "cheap first pass over a large corpus",
    "mistralai/mistral-small-24b-instruct": "fast, good on European-language filings",
}

# Order in which structured-output mechanisms are attempted.
_JSON_MODES = ("json_schema", "json_object", "nvext", "prompt")


class OpenAICompatBackend:
    """Chat-completions client with retries and negotiated JSON mode.

    Args:
        model: provider model identifier, e.g. ``meta/llama-3.3-70b-instruct``.
        api_key: bearer token. Read from ``env_var`` when omitted.
        base_url: endpoint root, including ``/v1``.
        temperature: kept at 0 by default. Extraction is a measurement, not a
            creative task, and a non-zero temperature makes the run
            irreproducible even with a fixed seed on most providers.
        seed: forwarded when the provider supports it. Note that seeds are
            best-effort almost everywhere; determinism is asserted by storing
            raw responses, not by trusting the seed.
        timeout: per-request timeout in seconds.
        max_retries: attempts for rate limits and transient 5xx errors.
        provider: label recorded in the manifest.
        env_var: environment variable consulted for the key.
    """

    def __init__(
        self,
        model: str,
        *,
        api_key: Optional[str] = None,
        base_url: str = NIM_BASE_URL,
        temperature: float = 0.0,
        top_p: float = 1.0,
        seed: Optional[int] = 0,
        max_tokens: int = 1536,
        timeout: float = 120.0,
        max_retries: int = 5,
        provider: str = "openai-compatible",
        env_var: str = "OPENAI_API_KEY",
        extra_body: Optional[Dict[str, Any]] = None,
    ):
        key = api_key or os.environ.get(env_var) or ""
        if not key:
            raise BackendError(
                f"no API key. Set {env_var} in your environment, or pass "
                f"--api-key. Never commit a key to the repository."
            )
        self._key = key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._max_retries = max_retries
        self._extra_body = dict(extra_body or {})
        self._json_mode: Optional[str] = None  # negotiated on first structured call
        self.info = BackendInfo(
            provider=provider,
            model=model,
            temperature=temperature,
            top_p=top_p,
            seed=seed,
            max_tokens=max_tokens,
            endpoint=self._base_url,
        )

    # -- HTTP ---------------------------------------------------------------

    def _client(self):
        import httpx

        return httpx.Client(
            timeout=self._timeout,
            headers={
                "Authorization": f"Bearer {self._key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "index-extractor/1.0",
            },
        )

    def _post(self, payload: dict) -> dict:
        import httpx

        last: Optional[Exception] = None
        for attempt in range(self._max_retries):
            try:
                with self._client() as client:
                    response = client.post(
                        f"{self._base_url}/chat/completions", json=payload
                    )
                if response.status_code == 429:
                    wait = float(response.headers.get("retry-after", 2**attempt))
                    raise RateLimited("rate limited by provider", retry_after=wait)
                if response.status_code >= 500:
                    raise RateLimited(
                        f"provider returned {response.status_code}",
                        retry_after=float(2**attempt),
                    )
                if response.status_code >= 400:
                    raise BackendError(
                        f"{response.status_code} from {self._base_url}: "
                        f"{_short(response.text)}"
                    )
                return response.json()
            except RateLimited as exc:
                last = exc
                if attempt == self._max_retries - 1:
                    break
                time.sleep(min(exc.retry_after, 30.0))
            except httpx.HTTPError as exc:
                last = exc
                if attempt == self._max_retries - 1:
                    break
                time.sleep(min(2**attempt, 30.0))
        raise BackendError(f"request failed after {self._max_retries} attempts: {last}")

    # -- structured output negotiation --------------------------------------

    def _payload(self, messages: List[dict], mode: str, json_schema: Optional[dict]) -> dict:
        payload: Dict[str, Any] = {
            "model": self.info.model,
            "messages": messages,
            "temperature": self.info.temperature,
            "top_p": self.info.top_p,
            "max_tokens": self.info.max_tokens,
            "stream": False,
        }
        if self.info.seed is not None:
            payload["seed"] = self.info.seed
        payload.update(self._extra_body)

        if json_schema is None or mode == "prompt":
            return payload
        if mode == "json_schema":
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "extraction",
                    "strict": True,
                    "schema": json_schema,
                },
            }
        elif mode == "json_object":
            payload["response_format"] = {"type": "json_object"}
        elif mode == "nvext":
            payload["nvext"] = {"guided_json": json_schema}
        return payload

    def complete(
        self,
        system: str,
        user: str,
        *,
        json_schema: Optional[dict] = None,
    ) -> Completion:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

        modes = (
            (self._json_mode,)
            if self._json_mode
            else (_JSON_MODES if json_schema else ("prompt",))
        )

        last_error: Optional[Exception] = None
        for mode in modes:
            try:
                data = self._post(self._payload(messages, mode, json_schema))
            except BackendError as exc:
                # A 4xx here means the endpoint rejected the structured-output
                # mechanism, not the prompt. Step down and try the next one.
                last_error = exc
                if mode == modes[-1]:
                    raise
                continue
            self._json_mode = mode
            return _to_completion(data)

        raise BackendError(str(last_error))

    # -- introspection -------------------------------------------------------

    def list_models(self) -> List[str]:
        """Model ids the endpoint currently offers, sorted."""
        with self._client() as client:
            response = client.get(f"{self._base_url}/models")
        if response.status_code >= 400:
            raise BackendError(f"{response.status_code}: {_short(response.text)}")
        payload = response.json()
        return sorted(str(m.get("id", "")) for m in payload.get("data", []))

    @property
    def negotiated_json_mode(self) -> Optional[str]:
        """Which structured-output mechanism this endpoint accepted."""
        return self._json_mode


class NIMBackend(OpenAICompatBackend):
    """NVIDIA NIM / build.nvidia.com.

    Reads the key from ``NVIDIA_API_KEY``, falling back to ``NGC_API_KEY``.
    Keys issued from build.nvidia.com begin with ``nvapi-``.
    """

    def __init__(self, model: str = "meta/llama-3.3-70b-instruct", **kwargs):
        kwargs.setdefault("base_url", NIM_BASE_URL)
        kwargs.setdefault("provider", "nvidia-nim")
        kwargs.setdefault("env_var", "NVIDIA_API_KEY")
        if not kwargs.get("api_key") and not os.environ.get(
            kwargs.get("env_var", "NVIDIA_API_KEY")
        ):
            fallback = os.environ.get("NGC_API_KEY")
            if fallback:
                kwargs["api_key"] = fallback
        super().__init__(model, **kwargs)


def _to_completion(data: dict) -> Completion:
    try:
        choice = data["choices"][0]
        text = choice["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise BackendError(f"unexpected response shape: {_short(json.dumps(data))}") from exc
    usage = data.get("usage") or {}
    return Completion(
        text=text,
        prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
        completion_tokens=int(usage.get("completion_tokens", 0) or 0),
        finish_reason=str(choice.get("finish_reason", "") or ""),
        raw=data,
    )


def _short(text: str, limit: int = 400) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "..."
