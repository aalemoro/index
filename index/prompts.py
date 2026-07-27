"""Prompt construction.

Two design decisions here are worth stating explicitly, because they are what
make the output auditable rather than merely plausible.

**The model copies, it does not compute.** Every value is requested as a
verbatim string exactly as it appears in the document -- ``"EUR 1,284.6
million"``, not ``1284.6``. Unit conversion, sign handling and date
normalisation happen afterwards in :mod:`index.values`, in ordinary Python that
can be unit tested and inspected. A model asked to convert billions to millions
will sometimes get it wrong, and when it does there is no way to tell from the
output. A model asked to copy a string either copied it or did not, and
:mod:`index.grounding` can check which.

**Absence is a first-class answer.** The instructions spend as much space on
when to return nothing as on what to return. Extraction pipelines that make
"not stated" hard to express produce datasets whose missing values have been
quietly replaced by the model's prior, which is the worst possible measurement
error: it is correlated with document characteristics.

The prompt text is hashed into the run manifest, so any edit to this file
changes the recorded prompt version and a reviewer can see that two runs are
not comparable.
"""

from __future__ import annotations

import hashlib
from typing import Dict, List, Optional, Sequence

from .backends.offline import DOCUMENT_CLOSE, DOCUMENT_OPEN
from .document import Segment
from .schema import ExtractionSchema, FieldSpec

__all__ = ["SYSTEM_PROMPT", "build_user_prompt", "build_json_schema", "prompt_version"]


SYSTEM_PROMPT = """\
You are a research assistant extracting structured data from financial and \
regulatory documents for an academic study. Your output is a measurement, and \
it will be checked against the source text automatically.

Follow these rules exactly.

1. COPY, DO NOT COMPUTE. Report every value exactly as it is written in the \
document, including its currency symbol, thousands separators, scale word \
("million", "bn"), percent sign and any parentheses. Do not convert units, do \
not rescale, do not do arithmetic, do not reformat dates. Downstream code \
handles all of that.

2. QUOTE YOUR SOURCE. For every value, return an "evidence" string: a \
contiguous, verbatim passage copied character-for-character from the excerpt \
between the document markers. It must be long enough to identify the value \
unambiguously - normally the full sentence or table row containing it - and it \
must contain the value itself. Do not paraphrase, do not join two separate \
passages, do not add ellipses, do not fix the document's typography.

3. IF IT IS NOT THERE, SAY SO. When the excerpt does not state a field, set \
"found" to false, "value" to null and "evidence" to an empty string. This is a \
correct and useful answer. Never guess from context, never infer from a \
related figure, never carry a value over from another field, and never use \
knowledge from outside the excerpt. A missing value costs the study nothing; \
an invented one corrupts it.

4. PREFER THE MOST SPECIFIC MATCH. When several passages could support a \
field, choose the one that matches the field's description most precisely. \
Prefer consolidated over parent-only figures, the current reporting period \
over comparatives, and audited over pro-forma, unless the field says otherwise.

5. RETURN ONLY JSON. One object, matching the requested structure, with no \
commentary before or after it.\
"""


def prompt_version() -> str:
    """Hash of the system prompt, recorded in the manifest."""
    return hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()[:12]


def _field_block(field: FieldSpec) -> str:
    lines = [f'- "{field.name}"']
    if field.description:
        lines.append(f"    what it is: {field.description.strip()}")
    lines.append(f"    expected form: {field.type_hint}")
    if field.guidance:
        lines.append(f"    how to choose: {field.guidance.strip()}")
    if field.examples:
        rendered = "; ".join(f'"{e}"' for e in field.examples[:3])
        lines.append(f"    examples of correct values: {rendered}")
    if field.required:
        lines.append("    this field is expected to be present in every document")
    return "\n".join(lines)


def build_user_prompt(
    schema: ExtractionSchema,
    segments: Sequence[Segment],
    *,
    document_name: str = "",
    fields: Optional[Sequence[FieldSpec]] = None,
) -> str:
    """Assemble the user turn: context, field definitions, document excerpt.

    Segments are labelled with their page number so the model can be asked, in
    a follow-up, which page a value came from, and so a human reading the
    prompt log can find the passage.
    """
    chosen = list(fields if fields is not None else schema.fields)
    parts: List[str] = []

    if schema.instructions.strip():
        parts.append("STUDY CONTEXT\n" + schema.instructions.strip())

    parts.append(
        "FIELDS TO EXTRACT\n"
        + "\n".join(_field_block(f) for f in chosen)
    )

    body = "\n\n".join(
        f"[page {segment.page}]\n{segment.text.strip()}" for segment in segments
    )
    label = f" from {document_name}" if document_name else ""
    parts.append(
        f"{DOCUMENT_OPEN}{label}\n{body}\n{DOCUMENT_CLOSE}"
    )

    parts.append(
        "Return one JSON object of the form "
        '{"fields": {"<field name>": {"value": <string or null>, '
        '"evidence": "<verbatim passage>", "found": <true or false>}}} '
        f"with exactly these keys: {', '.join(repr(f.name) for f in chosen)}."
    )

    return "\n\n".join(parts)


def build_json_schema(
    schema: ExtractionSchema, fields: Optional[Sequence[FieldSpec]] = None
) -> dict:
    """JSON Schema for constrained decoding.

    ``value`` is typed as a nullable string for every field except enums, in
    keeping with the copy-do-not-compute rule: the model's job is transcription
    and the type system is applied afterwards, where it can be tested. Enums
    are the exception because constraining the decoder to the permitted labels
    removes an entire class of error at no cost.
    """
    chosen = list(fields if fields is not None else schema.fields)
    properties: Dict[str, dict] = {}

    for field in chosen:
        if field.type == "enum":
            value_schema: dict = {
                "anyOf": [
                    {"type": "string", "enum": list(field.choices)},
                    {"type": "null"},
                ],
                "description": f"enum; one of {list(field.choices)}",
            }
        else:
            value_schema = {
                "type": ["string", "null"],
                "description": (
                    f"{field.type}; copied verbatim from the document. "
                    f"{field.description}".strip()
                ),
            }
        properties[field.name] = {
            "type": "object",
            "properties": {
                "value": value_schema,
                "evidence": {
                    "type": "string",
                    "description": "verbatim contiguous passage from the excerpt "
                    "that states this value; empty when not found",
                },
                "found": {
                    "type": "boolean",
                    "description": "false when the excerpt does not state this field",
                },
            },
            "required": ["value", "evidence", "found"],
            "additionalProperties": False,
        }

    return {
        "type": "object",
        "properties": {
            "fields": {
                "type": "object",
                "properties": properties,
                "required": [f.name for f in chosen],
                "additionalProperties": False,
            }
        },
        "required": ["fields"],
        "additionalProperties": False,
    }
