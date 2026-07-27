"""Getting JSON back out of a language model.

Even with constrained decoding, responses arrive wrapped in code fences, with a
preamble ("Here is the extracted data:"), with a trailing comma, or truncated
mid-object because the token budget ran out. Failing the whole document because
of any of these wastes a paid call and, worse, biases the resulting dataset
towards documents that happened to elicit tidy formatting.

The repairs here are strictly syntactic. Nothing in this module invents,
guesses or fills in a value: if a field is missing from the response it stays
missing, and a response that cannot be parsed raises rather than returning a
plausible empty result.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional, Tuple

__all__ = ["parse_json_response", "JSONRepairError"]


class JSONRepairError(ValueError):
    """The response could not be read as JSON, even after repair."""


_FENCE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)
_TRAILING_COMMA = re.compile(r",\s*([}\]])")


def parse_json_response(text: str) -> Tuple[dict, str]:
    """Parse a model response into a dict.

    Returns ``(payload, method)`` where ``method`` records which repair was
    needed -- ``"direct"``, ``"fenced"``, ``"scan"``, ``"repaired"`` or
    ``"closed"``. The method is written into the run manifest, because a run in
    which most responses needed repair is a run whose ``max_tokens`` or JSON
    mode is misconfigured, and that should be visible rather than silent.

    Raises:
        JSONRepairError: if no JSON object can be recovered.
    """
    if not text or not text.strip():
        raise JSONRepairError("empty response from model")

    stripped = text.strip()

    # 1. It is already valid JSON.
    parsed = _try(stripped)
    if parsed is not None:
        return parsed, "direct"

    # 2. It is fenced.
    fence = _FENCE.search(stripped)
    if fence:
        parsed = _try(fence.group(1).strip())
        if parsed is not None:
            return parsed, "fenced"

    # 3. There is an object somewhere inside prose.
    candidate = _first_balanced_object(stripped)
    if candidate is not None:
        parsed = _try(candidate)
        if parsed is not None:
            return parsed, "scan"

        # 4. Syntactic repairs on that candidate.
        repaired = _TRAILING_COMMA.sub(r"\1", candidate)
        parsed = _try(repaired)
        if parsed is not None:
            return parsed, "repaired"

    # 5. Truncated mid-object: close the open brackets and retry.
    closed = _close_brackets(stripped)
    if closed is not None:
        parsed = _try(closed)
        if parsed is not None:
            return parsed, "closed"

    raise JSONRepairError(
        f"could not parse a JSON object from the response "
        f"(first 200 chars: {stripped[:200]!r})"
    )


def _try(text: str) -> Optional[dict]:
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def _first_balanced_object(text: str) -> Optional[str]:
    """The first ``{...}`` whose braces balance, ignoring braces in strings."""
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_string = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def _close_brackets(text: str) -> Optional[str]:
    """Close an object truncated by the token limit.

    The guiding rule is that recovery may keep complete entries and must drop
    incomplete ones. Naively appending the missing brackets does not satisfy
    that: a response cut off at ``"total_assets": {"val`` would close to
    ``"total_assets": {}``, and an empty object reads downstream as a field the
    model considered and found absent. That is a fabricated observation, and a
    fabricated *absence* is the most dangerous kind, because nothing about it
    looks wrong.

    So the truncated tail is walked back past any dangling key, unterminated
    string or empty value container before the brackets are balanced. A
    container that ends up genuinely empty is left empty rather than being
    removed along with its own key, so the surrounding structure survives and
    the caller can see which fields did not make it.
    """
    start = text.find("{")
    if start == -1:
        return None
    body = text[start:]

    if not _needed_closers(body):
        return None

    trimmed = _trim_incomplete_tail(body)
    closers = _needed_closers(trimmed)
    if not closers:
        return None
    return trimmed + "".join(closers)


def _needed_closers(text: str) -> list:
    """Closing brackets required to balance ``text``, outermost last."""
    stack: list = []
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in "}]" and stack:
            stack.pop()
    return list(reversed(stack))


def _trim_incomplete_tail(body: str) -> str:
    """Walk back to the last point at which the JSON was still well formed."""
    text = _drop_unterminated_string(body)

    while True:
        text = text.rstrip()
        if text.endswith(","):
            text = text[:-1].rstrip()
            continue
        if text.endswith(":"):
            text = _drop_dangling_key(text)
            continue
        if text and text[-1] in "{[":
            # An empty container is a valid stopping point unless it was opened
            # as the value of a key, in which case that key has no value yet.
            before = text[:-1].rstrip()
            if before.endswith(":"):
                text = _drop_dangling_key(before)
                continue
            return text
        if text.endswith('"') and _is_dangling_key(text):
            text = _drop_key_string(text)
            continue
        return text


def _drop_unterminated_string(body: str) -> str:
    """Cut a string literal that the truncation left open."""
    in_string = False
    escaped = False
    opened_at = -1
    for i, ch in enumerate(body):
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
            opened_at = i
    return body[:opened_at] if in_string and opened_at >= 0 else body


def _is_dangling_key(text: str) -> bool:
    """True when ``text`` ends with a quoted string in key position."""
    opening = _string_start(text)
    if opening is None:
        return False
    before = text[:opening].rstrip()
    return before.endswith("{") or before.endswith(",")


def _drop_key_string(text: str) -> str:
    opening = _string_start(text)
    if opening is None:
        return text
    head = text[:opening].rstrip()
    return head[:-1].rstrip() if head.endswith(",") else head


def _drop_dangling_key(text: str) -> str:
    """Remove a trailing ``"key":`` and any comma that preceded it."""
    colon = text.rfind(":")
    if colon == -1:
        return text
    head = _drop_key_string(text[:colon].rstrip())
    return head[:-1].rstrip() if head.endswith(",") else head


def _string_start(text: str) -> Optional[int]:
    """Index of the opening quote of the string literal ``text`` ends with."""
    if not text.endswith('"'):
        return None
    i = len(text) - 2
    while i >= 0:
        if text[i] == '"':
            backslashes = 0
            j = i - 1
            while j >= 0 and text[j] == "\\":
                backslashes += 1
                j -= 1
            if backslashes % 2 == 0:
                return i
        i -= 1
    return None
