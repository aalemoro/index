"""Backends that need no network.

Two of them, for two different jobs.

:class:`ScriptedBackend` replays canned responses. It is what the test suite
runs against, so the pipeline can be exercised end to end -- prompting,
grounding, value checking, manifests, reports -- without a key, without cost
and without a network call whose result changes between runs.

:class:`RuleBackend` is a real, if unsophisticated, extractor: keyword-scored
sentence selection plus a type-aware value regex. It exists because a study
that reports "the language model achieved 94% accuracy" without saying what a
regex achieves has not established that the model was necessary. Running the
same schema through this backend gives the baseline column of that comparison,
and it costs nothing to produce.
"""

from __future__ import annotations

import json
import re
from typing import Dict, List, Optional, Sequence

from ..values import _NUMBER_RE, _ISO_DATE, _NUM_DATE, _TEXT_DATE_DMY, _TEXT_DATE_MDY
from .base import BackendInfo, Completion

__all__ = ["ScriptedBackend", "RuleBackend", "DOCUMENT_OPEN", "DOCUMENT_CLOSE"]

# Delimiters the prompt builder wraps the document excerpt in. Offline backends
# rely on them to recover the source text; the model is told to quote only from
# between them.
DOCUMENT_OPEN = "<<<BEGIN DOCUMENT EXCERPT"
DOCUMENT_CLOSE = "END DOCUMENT EXCERPT>>>"

_STOPWORDS = frozenset(
    """
    a an and are as at be been by for from has have if in into is it its of on or
    that the their there these this to was were what when which who will with
    total value amount number date figure reported
    """.split()
)
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")
_WORD = re.compile(r"[a-z0-9]+")


class ScriptedBackend:
    """Replays a fixed sequence of responses.

    Args:
        responses: strings returned in order. A dict is JSON-encoded for you.
            Once exhausted, the last response repeats, so a test that adds a
            field does not have to extend the script.
        model: label recorded in the manifest.
    """

    def __init__(self, responses: Sequence[object], *, model: str = "scripted"):
        if not responses:
            raise ValueError("ScriptedBackend needs at least one response")
        self._responses = [
            r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)
            for r in responses
        ]
        self._calls = 0
        self.prompts: List[tuple[str, str]] = []
        self.info = BackendInfo(
            provider="offline-scripted", model=model, temperature=0.0, seed=0
        )

    def complete(self, system: str, user: str, *, json_schema: Optional[dict] = None) -> Completion:
        self.prompts.append((system, user))
        index = min(self._calls, len(self._responses) - 1)
        self._calls += 1
        text = self._responses[index]
        return Completion(
            text=text,
            prompt_tokens=len(system.split()) + len(user.split()),
            completion_tokens=len(text.split()),
            finish_reason="stop",
        )

    @property
    def call_count(self) -> int:
        return self._calls


class RuleBackend:
    """A deterministic keyword-and-regex extractor, used as the null model.

    For each requested field it scores every sentence of the excerpt by how
    many of the field's content words it contains, breaks ties by preferring
    sentences that contain a value of the right shape, and returns the best
    sentence as evidence together with the first well-typed value inside it.

    It is not trying to be good. It is trying to be honest about how much of
    the task is solvable without a language model.
    """

    def __init__(self, *, model: str = "rule-baseline-v1"):
        self.info = BackendInfo(
            provider="offline-rule", model=model, temperature=0.0, seed=0
        )
        self._calls = 0

    def complete(self, system: str, user: str, *, json_schema: Optional[dict] = None) -> Completion:
        self._calls += 1
        excerpt = _extract_document(user)
        fields = _fields_from_schema(json_schema)
        payload = {
            name: self._extract_field(excerpt, name, spec)
            for name, spec in fields.items()
        }
        text = json.dumps({"fields": payload}, ensure_ascii=False)
        return Completion(text=text, finish_reason="stop", completion_tokens=len(text.split()))

    # -- extraction ----------------------------------------------------------

    def _extract_field(self, excerpt: str, name: str, spec: dict) -> dict:
        sentences = [s.strip() for s in _SENTENCE.split(excerpt) if s.strip()]
        if not sentences:
            return {"value": None, "evidence": "", "found": False}

        keywords = _keywords(name, spec.get("description", ""))
        kind = _kind_of(spec)

        best_score = -1.0
        best_sentence = ""
        for sentence in sentences:
            words = set(_WORD.findall(sentence.lower()))
            overlap = sum(1 for k in keywords if k in words)
            if not overlap:
                continue
            score = overlap / max(len(keywords), 1)
            if _value_of_kind(sentence, kind, spec) is not None:
                score += 0.5
            score -= min(len(sentence), 600) / 6000.0  # prefer tighter evidence
            if score > best_score:
                best_score = score
                best_sentence = sentence

        if not best_sentence:
            return {"value": None, "evidence": "", "found": False}

        value = _value_of_kind(best_sentence, kind, spec)
        return {
            "value": value,
            "evidence": best_sentence,
            "found": value is not None,
        }

    @property
    def call_count(self) -> int:
        return self._calls


# -- helpers -----------------------------------------------------------------


def _extract_document(user_prompt: str) -> str:
    start = user_prompt.find(DOCUMENT_OPEN)
    end = user_prompt.find(DOCUMENT_CLOSE)
    if start == -1 or end == -1 or end <= start:
        return user_prompt
    return user_prompt[start + len(DOCUMENT_OPEN) : end].strip()


def _fields_from_schema(json_schema: Optional[dict]) -> Dict[str, dict]:
    """Recover the requested fields from the JSON Schema sent to the model."""
    if not json_schema:
        return {}
    node = json_schema.get("properties", {}).get("fields", {})
    props = node.get("properties", {})
    return {name: spec for name, spec in props.items() if isinstance(spec, dict)}


def _enum_choices(value_schema: dict) -> List[str]:
    """Permitted labels, wherever the schema puts them.

    ``build_json_schema`` nests an enum under ``anyOf`` so that null stays
    permitted, so a top-level ``enum`` key is never present. Reading only the
    top level -- as this did originally -- meant every enum field fell through
    to the string branch and came back as a whole sentence, which then failed
    to parse. The baseline scored worse than it should have, and the test
    asserting it leaves headroom for a model passed for the wrong reason.
    """
    if isinstance(value_schema.get("enum"), list):
        return [str(c) for c in value_schema["enum"]]
    for branch in value_schema.get("anyOf", []):
        if isinstance(branch, dict) and isinstance(branch.get("enum"), list):
            return [str(c) for c in branch["enum"]]
    return []


def _kind_of(spec: dict) -> str:
    """Infer the value type from the per-field JSON Schema fragment."""
    value = spec.get("properties", {}).get("value", {})
    if _enum_choices(value):
        return "enum"
    described = (value.get("description") or "").lower()
    for kind in ("percent", "currency", "integer", "number", "date", "boolean"):
        if kind in described:
            return kind
    declared = value.get("type")
    if isinstance(declared, list):
        declared = next((t for t in declared if t != "null"), None)
    if isinstance(declared, str) and declared in {"number", "integer", "boolean"}:
        return declared
    return "string"


def _keywords(name: str, description: str) -> List[str]:
    tokens = _WORD.findall(f"{name.replace('_', ' ')} {description}".lower())
    seen: List[str] = []
    for token in tokens:
        if len(token) > 2 and token not in _STOPWORDS and token not in seen:
            seen.append(token)
    return seen[:12]


def _value_of_kind(sentence: str, kind: str, spec: dict) -> Optional[str]:
    if kind in {"number", "integer", "currency", "percent"}:
        match = _NUMBER_RE.search(sentence)
        return match.group(0).strip() if match else None
    if kind == "date":
        for regex in (_ISO_DATE, _TEXT_DATE_DMY, _TEXT_DATE_MDY, _NUM_DATE):
            match = regex.search(sentence)
            if match:
                return match.group(0).strip()
        return None
    if kind == "enum":
        choices = _enum_choices(spec.get("properties", {}).get("value", {}))
        lowered = sentence.lower()
        for choice in choices:
            if choice and str(choice).lower() in lowered:
                return str(choice)
        return None
    if kind == "boolean":
        return "true"
    # A string field: return the clause after a colon, else the sentence.
    if ":" in sentence:
        tail = sentence.split(":", 1)[1].strip()
        if tail:
            return tail[:200]
    return sentence[:200]
