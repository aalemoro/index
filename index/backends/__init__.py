"""Model backends.

``build_backend`` is the single entry point used by the CLI, so adding a
provider means adding one branch here rather than touching the pipeline.
"""

from __future__ import annotations

from typing import Optional

from .base import Backend, BackendError, BackendInfo, Completion, RateLimited
from .offline import RuleBackend, ScriptedBackend
from .openai_compat import (
    NIM_BASE_URL,
    RECOMMENDED_MODELS,
    NIMBackend,
    OpenAICompatBackend,
)

__all__ = [
    "Backend",
    "BackendError",
    "BackendInfo",
    "Completion",
    "RateLimited",
    "NIMBackend",
    "OpenAICompatBackend",
    "RuleBackend",
    "ScriptedBackend",
    "build_backend",
    "NIM_BASE_URL",
    "RECOMMENDED_MODELS",
    "PROVIDERS",
]

PROVIDERS = {
    "nim": "NVIDIA NIM (build.nvidia.com). Key from NVIDIA_API_KEY.",
    "openai-compatible": "Any OpenAI-compatible endpoint. Key from OPENAI_API_KEY.",
    "rule": "Offline keyword+regex baseline. No key, no network.",
}


def build_backend(
    provider: str,
    model: Optional[str] = None,
    *,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    temperature: float = 0.0,
    seed: Optional[int] = 0,
    max_tokens: int = 1536,
) -> Backend:
    """Construct a backend by name.

    Raises:
        BackendError: for an unknown provider, or a missing API key.
    """
    key = provider.strip().lower()

    if key == "rule":
        return RuleBackend()

    if key in {"nim", "nvidia", "nvidia-nim"}:
        return NIMBackend(
            model or "meta/llama-3.3-70b-instruct",
            api_key=api_key,
            base_url=base_url or NIM_BASE_URL,
            temperature=temperature,
            seed=seed,
            max_tokens=max_tokens,
        )

    if key in {"openai-compatible", "openai", "compat"}:
        if not base_url:
            raise BackendError(
                "the openai-compatible provider needs --base-url, "
                "e.g. https://api.openai.com/v1"
            )
        return OpenAICompatBackend(
            model or "gpt-4o-mini",
            api_key=api_key,
            base_url=base_url,
            temperature=temperature,
            seed=seed,
            max_tokens=max_tokens,
        )

    raise BackendError(
        f"unknown provider {provider!r}. Available: {', '.join(sorted(PROVIDERS))}"
    )
