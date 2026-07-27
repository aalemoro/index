"""Backend interface.

A backend is anything that can turn a prompt into text. Index treats the model
as a replaceable component and records exactly which one was used, because the
alternative -- a pipeline whose behaviour depends on an unversioned remote
service -- cannot be replicated by anyone, including its author, six months
later.

Every backend must report a :class:`BackendInfo` describing itself precisely
enough that the run can be repeated: provider, model identifier, sampling
parameters and endpoint. That record goes into the run manifest verbatim.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Optional, Protocol, runtime_checkable

__all__ = ["BackendInfo", "Completion", "Backend", "BackendError", "RateLimited"]


class BackendError(RuntimeError):
    """A backend failed in a way the caller cannot fix by retrying."""


class RateLimited(BackendError):
    """The provider asked us to slow down. Retried automatically."""

    def __init__(self, message: str, retry_after: float = 1.0):
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(frozen=True)
class BackendInfo:
    """Everything needed to identify the model that produced a run."""

    provider: str
    model: str
    temperature: float = 0.0
    top_p: float = 1.0
    seed: Optional[int] = 0
    max_tokens: int = 1024
    endpoint: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return asdict(self)

    @property
    def fingerprint(self) -> str:
        """Short hash of the full configuration, for at-a-glance comparison."""
        blob = repr(sorted(self.as_dict().items()))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]

    def describe(self) -> str:
        return f"{self.provider}:{self.model} (T={self.temperature}, seed={self.seed})"


@dataclass(frozen=True)
class Completion:
    """A single model response."""

    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    finish_reason: str = ""
    raw: Optional[dict] = None

    @property
    def truncated(self) -> bool:
        """True when the model ran out of budget mid-answer.

        Worth surfacing: a truncated response is the most common cause of a
        JSON parse failure, and raising ``max_tokens`` fixes it.
        """
        return self.finish_reason in {"length", "max_tokens"}


@runtime_checkable
class Backend(Protocol):
    """The contract every backend implements."""

    info: BackendInfo

    def complete(
        self,
        system: str,
        user: str,
        *,
        json_schema: Optional[dict] = None,
    ) -> Completion:
        """Return the model's response to a system + user prompt.

        Args:
            system: role instructions, constant across a run.
            user: the document excerpt and the fields to extract.
            json_schema: when given, the backend should constrain decoding to
                this JSON Schema if the provider supports it, and otherwise
                fall back to plain JSON mode. Callers must not assume the
                result parses; :mod:`index.jsonio` repairs what it can.
        """
        ...
