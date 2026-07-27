"""The extraction pipeline.

One document goes in; one row of typed, cited values comes out, together with
the reason for every cell that is not there. The stages are:

1. **Retrieve** -- score the document's segments against the schema and select
   an excerpt within the character budget (:mod:`index.retrieval`).
2. **Prompt** -- ask the model to copy values verbatim with a supporting quote
   (:mod:`index.prompts`).
3. **Parse** -- recover JSON from the response, repairing syntax only
   (:mod:`index.jsonio`).
4. **Type** -- turn each verbatim string into a typed value
   (:mod:`index.values`).
5. **Ground** -- locate the supporting quote in the source and resolve it to a
   page and character span (:mod:`index.grounding`).
6. **Check** -- confirm the typed value is actually derivable from that quote
   (:func:`index.values.supports_value`).

A value is admitted to the dataset only if it clears every stage. Everything
else is retained with a status explaining where it fell over, because the
distribution of those statuses is the diagnostic that tells you whether to
trust the run.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field as dc_field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .backends.base import Backend, BackendError
from .document import Document, Segment
from .grounding import DEFAULT_MIN_RATIO, Grounder, GroundingResult
from .jsonio import JSONRepairError, parse_json_response
from .prompts import build_json_schema, build_user_prompt, SYSTEM_PROMPT
from .retrieval import ScoredSegment, select_segments
from .schema import ExtractionSchema, FieldSpec
from .values import ParsedValue, coerce, supports_value

__all__ = [
    "Status",
    "FieldResult",
    "DocumentResult",
    "Extractor",
    "ExtractionSettings",
    "load_results",
]


class Status(str, Enum):
    """Why a cell is, or is not, in the dataset."""

    EXTRACTED = "extracted"      # typed, grounded, and supported by its quote
    ABSENT = "absent"            # the model reported the field is not stated
    UNGROUNDED = "ungrounded"    # a value was given but its quote is not in the source
    UNSUPPORTED = "unsupported"  # the quote is real but does not support the value
    INVALID = "invalid"          # the value does not parse as its declared type
    MISSING = "missing"          # the model omitted the field entirely
    ERROR = "error"              # the call itself failed

    @property
    def accepted(self) -> bool:
        return self is Status.EXTRACTED

    @property
    def needs_review(self) -> bool:
        """Statuses a human should look at before trusting the run."""
        return self in {Status.UNGROUNDED, Status.UNSUPPORTED, Status.INVALID}


@dataclass
class FieldResult:
    """One cell of the output table, with its provenance."""

    name: str
    status: Status
    value: Any = None
    raw_value: str = ""
    evidence: str = ""
    grounding: Optional[GroundingResult] = None
    reason: str = ""
    parse_note: str = ""
    ambiguous: bool = False

    @property
    def accepted(self) -> bool:
        return self.status.accepted

    @property
    def page(self) -> Optional[int]:
        return self.grounding.span.page if self.grounding and self.grounding.span else None

    @property
    def span(self) -> Optional[Tuple[int, int]]:
        if self.grounding and self.grounding.span:
            return (self.grounding.span.char_start, self.grounding.span.char_end)
        return None

    def cite(self, doc_name: str) -> str:
        if self.grounding and self.grounding.span:
            return self.grounding.span.cite(doc_name)
        return f"{doc_name} (no citation: {self.status.value})"

    def as_dict(self) -> dict:
        return {
            "field": self.name,
            "status": self.status.value,
            "value": self.value,
            "raw_value": self.raw_value,
            "evidence": self.evidence,
            "page": self.page,
            "span": list(self.span) if self.span else None,
            "reason": self.reason,
            "parse_note": self.parse_note,
            "ambiguous": self.ambiguous,
            "grounding": self.grounding.as_dict() if self.grounding else None,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "FieldResult":
        """Rebuild from :meth:`as_dict`, so results survive a round trip to disk.

        ``index sample`` and ``index validate`` run against a saved results
        file, often days after the extraction. Reconstructing the grounding
        span here means the sampling sheet can still show the source passage
        without re-parsing every PDF.
        """
        from .grounding import GroundingResult, Span

        grounding = None
        raw_grounding = data.get("grounding")
        if raw_grounding:
            raw_span = raw_grounding.get("span")
            span = Span(**raw_span) if raw_span else None
            grounding = GroundingResult(
                grounded=bool(raw_grounding.get("grounded", False)),
                method=str(raw_grounding.get("method", "")),
                ratio=float(raw_grounding.get("ratio", 0.0) or 0.0),
                span=span,
                occurrences=int(raw_grounding.get("occurrences", 0) or 0),
                note=str(raw_grounding.get("note", "")),
            )
        return cls(
            name=str(data.get("field", "")),
            status=Status(data.get("status", "missing")),
            value=data.get("value"),
            raw_value=str(data.get("raw_value", "")),
            evidence=str(data.get("evidence", "")),
            grounding=grounding,
            reason=str(data.get("reason", "")),
            parse_note=str(data.get("parse_note", "")),
            ambiguous=bool(data.get("ambiguous", False)),
        )


@dataclass
class DocumentResult:
    """Everything produced for one document."""

    document_path: str
    document_name: str
    sha256: str
    page_count: int
    fields: Dict[str, FieldResult] = dc_field(default_factory=dict)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0
    seconds: float = 0.0
    excerpt_chars: int = 0
    excerpt_pages: List[int] = dc_field(default_factory=list)
    json_repairs: List[str] = dc_field(default_factory=list)
    errors: List[str] = dc_field(default_factory=list)
    started_at: str = ""

    # -- summaries -----------------------------------------------------------

    @property
    def accepted_count(self) -> int:
        return sum(1 for f in self.fields.values() if f.accepted)

    @property
    def review_count(self) -> int:
        return sum(1 for f in self.fields.values() if f.status.needs_review)

    def status_counts(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for result in self.fields.values():
            counts[result.status.value] = counts.get(result.status.value, 0) + 1
        return dict(sorted(counts.items()))

    def row(self) -> Dict[str, Any]:
        """The dataset row: accepted values only, everything else null.

        This is the deliberate default. If you want the unaccepted values too,
        read them from the JSON output, where they are all present with their
        status -- but they should not silently enter a regression.
        """
        row: Dict[str, Any] = {
            "document": self.document_name,
            "sha256": self.sha256,
        }
        for name, result in self.fields.items():
            row[name] = result.value if result.accepted else None
            row[f"{name}__page"] = result.page if result.accepted else None
            row[f"{name}__status"] = result.status.value
        return row

    def as_dict(self) -> dict:
        return {
            "document": {
                "path": self.document_path,
                "name": self.document_name,
                "sha256": self.sha256,
                "pages": self.page_count,
            },
            "fields": {n: r.as_dict() for n, r in self.fields.items()},
            "usage": {
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "calls": self.calls,
                "seconds": round(self.seconds, 3),
            },
            "retrieval": {
                "excerpt_chars": self.excerpt_chars,
                "excerpt_pages": self.excerpt_pages,
            },
            "json_repairs": self.json_repairs,
            "errors": self.errors,
            "started_at": self.started_at,
            "status_counts": self.status_counts(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "DocumentResult":
        document = data.get("document", {})
        usage = data.get("usage", {})
        retrieval = data.get("retrieval", {})
        return cls(
            document_path=str(document.get("path", "")),
            document_name=str(document.get("name", "")),
            sha256=str(document.get("sha256", "")),
            page_count=int(document.get("pages", 0) or 0),
            fields={
                name: FieldResult.from_dict(cell)
                for name, cell in (data.get("fields") or {}).items()
            },
            prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
            completion_tokens=int(usage.get("completion_tokens", 0) or 0),
            calls=int(usage.get("calls", 0) or 0),
            seconds=float(usage.get("seconds", 0.0) or 0.0),
            excerpt_chars=int(retrieval.get("excerpt_chars", 0) or 0),
            excerpt_pages=list(retrieval.get("excerpt_pages") or []),
            json_repairs=list(data.get("json_repairs") or []),
            errors=list(data.get("errors") or []),
            started_at=str(data.get("started_at", "")),
        )


def load_results(path) -> List[DocumentResult]:
    """Read a results JSON file written by ``index extract``.

    Raises:
        ValueError: if the file is not a results file. Checked rather than
            assumed, because the alternative is an ``AttributeError`` traceback
            several frames deep when someone passes the manifest by mistake.
    """
    import json
    from pathlib import Path as _Path

    try:
        payload = json.loads(_Path(path).read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{_Path(path).name} is not valid JSON: {exc}") from exc

    if isinstance(payload, dict):
        entries = payload.get("results", [])
    elif isinstance(payload, list):
        entries = payload
    else:
        entries = None

    if not isinstance(entries, list) or any(not isinstance(e, dict) for e in entries):
        raise ValueError(
            f"{_Path(path).name} does not look like a results file. Expected the "
            f"results.json written by `index extract`."
        )
    return [DocumentResult.from_dict(entry) for entry in entries]


@dataclass(frozen=True)
class ExtractionSettings:
    """Knobs that affect the output, all recorded in the manifest."""

    max_excerpt_chars: int = 24_000
    fields_per_call: int = 8
    min_grounding_ratio: float = DEFAULT_MIN_RATIO
    require_grounding: bool = True
    require_value_support: bool = True

    def as_dict(self) -> dict:
        return {
            "max_excerpt_chars": self.max_excerpt_chars,
            "fields_per_call": self.fields_per_call,
            "min_grounding_ratio": self.min_grounding_ratio,
            "require_grounding": self.require_grounding,
            "require_value_support": self.require_value_support,
        }


class Extractor:
    """Runs a schema over documents with a given backend."""

    def __init__(
        self,
        schema: ExtractionSchema,
        backend: Backend,
        *,
        settings: Optional[ExtractionSettings] = None,
        on_progress: Optional[Callable[[str], None]] = None,
    ):
        self.schema = schema
        self.backend = backend
        self.settings = settings or ExtractionSettings()
        self._on_progress = on_progress or (lambda _msg: None)

    # -- public API ----------------------------------------------------------

    def extract(self, document: Document) -> DocumentResult:
        """Extract every schema field from one document."""
        started = time.monotonic()
        result = DocumentResult(
            document_path=str(document.path),
            document_name=document.path.name,
            sha256=document.sha256,
            page_count=document.page_count,
            started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        grounder = Grounder(document, min_ratio=self.settings.min_grounding_ratio)
        pages: set[int] = set()

        for batch in self._batches():
            segments, _ = select_segments(
                document, batch, max_chars=self.settings.max_excerpt_chars
            )
            result.excerpt_chars += sum(len(s.text) for s in segments)
            pages.update(s.page for s in segments)

            payload = self._call(document, batch, segments, result)
            if payload is None:
                for spec in batch:
                    result.fields[spec.name] = FieldResult(
                        name=spec.name,
                        status=Status.ERROR,
                        reason=result.errors[-1] if result.errors else "call failed",
                    )
                continue

            for spec in batch:
                result.fields[spec.name] = self._resolve_field(
                    spec, payload.get(spec.name), grounder, segments
                )

        result.excerpt_pages = sorted(pages)
        result.seconds = time.monotonic() - started
        self._on_progress(
            f"{result.document_name}: {result.accepted_count}/{len(self.schema.fields)} "
            f"extracted, {result.review_count} to review"
        )
        return result

    def extract_many(self, documents: Sequence[Document]) -> List[DocumentResult]:
        return [self.extract(doc) for doc in documents]

    # -- internals -----------------------------------------------------------

    def _batches(self) -> List[List[FieldSpec]]:
        """Split fields into per-call groups.

        Batching matters for accuracy, not just cost: retrieval is run per
        batch, so a batch of related fields gets an excerpt targeted at them,
        while one enormous call gets an excerpt that is a compromise between
        every field in the schema.
        """
        size = max(1, self.settings.fields_per_call)
        fields = list(self.schema.fields)
        return [fields[i : i + size] for i in range(0, len(fields), size)]

    def _call(
        self,
        document: Document,
        batch: Sequence[FieldSpec],
        segments: Sequence[Segment],
        result: DocumentResult,
    ) -> Optional[Dict[str, Any]]:
        user = build_user_prompt(
            self.schema, segments, document_name=document.path.name, fields=batch
        )
        json_schema = build_json_schema(self.schema, batch)

        try:
            completion = self.backend.complete(
                SYSTEM_PROMPT, user, json_schema=json_schema
            )
        except BackendError as exc:
            result.errors.append(f"backend error: {exc}")
            return None

        result.calls += 1
        result.prompt_tokens += completion.prompt_tokens
        result.completion_tokens += completion.completion_tokens

        if completion.truncated:
            result.errors.append(
                "response hit the token limit; raise --max-tokens or lower "
                "--fields-per-call"
            )

        try:
            payload, method = parse_json_response(completion.text)
        except JSONRepairError as exc:
            result.errors.append(str(exc))
            return None

        if method != "direct":
            result.json_repairs.append(method)

        fields = payload.get("fields")
        return fields if isinstance(fields, dict) else payload

    def _resolve_field(
        self,
        spec: FieldSpec,
        entry: Any,
        grounder: Grounder,
        segments: Sequence[Segment],
    ) -> FieldResult:
        if entry is None:
            return FieldResult(
                name=spec.name,
                status=Status.MISSING,
                reason="the model did not return this field",
            )

        if not isinstance(entry, dict):
            # Some models flatten to {"field": "value"}. Accept it, but then
            # there is no evidence, so it can never be grounded.
            entry = {"value": entry, "evidence": "", "found": entry is not None}

        # "found" alone is not an answer. A response truncated at
        # ``"b": {"found": false`` recovers to an entry carrying only that key,
        # and treating it as a legitimate absence manufactures an observation
        # -- the fabricated-absence failure the whole repair path exists to
        # avoid. An authoritative answer needs a value or an evidence key.
        if not any(key in entry for key in ("value", "evidence")):
            # An entry with none of the expected keys is a truncation artefact,
            # not an answer. Reporting it as "absent" would manufacture an
            # observation: it would assert the document does not state the
            # field, when in fact the model never got to say.
            return FieldResult(
                name=spec.name,
                status=Status.MISSING,
                reason="the model's answer for this field was incomplete "
                "(most often a truncated response: raise --max-tokens)",
            )

        raw_value = entry.get("value")
        evidence = str(entry.get("evidence") or "")
        found = bool(entry.get("found", raw_value is not None))

        if not found or raw_value in (None, "", "null", "N/A"):
            return FieldResult(
                name=spec.name,
                status=Status.ABSENT,
                evidence=evidence,
                reason="not stated in the excerpt",
            )

        parsed: ParsedValue = coerce(raw_value, spec)
        if not parsed.ok:
            return FieldResult(
                name=spec.name,
                status=Status.INVALID,
                raw_value=str(raw_value),
                evidence=evidence,
                reason=parsed.error,
            )

        hint = (segments[0].char_start, segments[-1].char_end) if segments else None
        grounding = grounder.ground(evidence, hint_span=hint)

        if not grounding.grounded:
            status = Status.UNGROUNDED if self.settings.require_grounding else Status.EXTRACTED
            return FieldResult(
                name=spec.name,
                status=status,
                value=parsed.value if status is Status.EXTRACTED else None,
                raw_value=str(raw_value),
                evidence=evidence,
                grounding=grounding,
                reason=grounding.note or "evidence not found in the source document",
                parse_note=parsed.note,
                ambiguous=parsed.ambiguous,
            )

        # The evidence span found in the source is preferred over the model's
        # own transcription of it: if the two differ, the source is what the
        # document says, and checking against the model's copy would let a
        # mistranscribed quote validate a mistranscribed value.
        source_text = grounding.span.text if grounding.span else evidence
        supported, why = supports_value(parsed, source_text, spec)

        if not supported:
            if self.settings.require_value_support:
                return FieldResult(
                    name=spec.name,
                    status=Status.UNSUPPORTED,
                    raw_value=str(raw_value),
                    evidence=evidence,
                    grounding=grounding,
                    reason=why,
                    parse_note=parsed.note,
                    ambiguous=parsed.ambiguous,
                )
            reason = f"value support check failed but was not enforced: {why}"
        else:
            # `why` is non-empty when the value is supported only under an
            # assumed scale. That is accepted but flagged, not silently passed.
            reason = why

        return FieldResult(
            name=spec.name,
            status=Status.EXTRACTED,
            value=parsed.value,
            raw_value=str(raw_value),
            evidence=evidence,
            grounding=grounding,
            reason=reason,
            parse_note=parsed.note,
            ambiguous=bool(parsed.ambiguous or grounding.ambiguous or reason),
        )
