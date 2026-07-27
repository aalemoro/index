"""The extraction schema: what to pull out of a document, and how to read it.

A schema is a small YAML file that a researcher writes once and then version
controls alongside their code. It is deliberately not a prompt. A prompt is a
paragraph whose meaning drifts when you reword it; a schema is a typed contract
whose hash goes into the run manifest, so "which definition of leverage did the
February run use?" has an answer.

Example::

    name: bank_disclosures
    version: 3
    dayfirst: true
    fields:
      - name: total_assets
        type: currency
        unit: millions
        description: Total consolidated assets at the reporting date.
        guidance: >
          Take the consolidated figure, not the parent-only one. If the
          balance sheet is stated in thousands, convert.
      - name: reporting_date
        type: date
      - name: regulator
        type: enum
        choices: [ECB, EBA, national, none]
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

__all__ = ["FieldSpec", "ExtractionSchema", "load_schema", "FIELD_TYPES"]

FIELD_TYPES = (
    "string",
    "number",
    "integer",
    "currency",
    "percent",
    "date",
    "boolean",
    "enum",
)

FieldType = Literal[
    "string", "number", "integer", "currency", "percent", "date", "boolean", "enum"
]


class FieldSpec(BaseModel):
    """One column of the resulting dataset."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(
        ...,
        description="Column name in the output. Must be a valid identifier.",
        min_length=1,
        max_length=64,
    )
    type: FieldType = "string"
    description: str = Field(
        "",
        description="What this field means, in the researcher's own words. "
        "Shown to the model verbatim, so it should read like an instruction "
        "to a research assistant.",
    )
    guidance: str = Field(
        "",
        description="Disambiguation rules: which figure to prefer, what to do "
        "when several candidates appear, what to ignore.",
    )
    required: bool = Field(
        False,
        description="When true, a document with no value for this field is "
        "reported as a failure rather than a legitimate absence.",
    )
    unit: str = Field(
        "units",
        description="Unit the value should be expressed in: units, thousands, "
        "millions, billions.",
    )
    source_scale: str = Field(
        "",
        description="Scale these documents state the field in when the figure "
        "carries no scale word of its own -- the 'in thousands of pounds' that "
        "appears once in a column header and never again. An inline scale word "
        "always takes precedence, so a corpus mixing conventions still reads "
        "correctly. Leave empty to assume plain units.",
    )
    choices: List[str] = Field(
        default_factory=list, description="Permitted labels, for enum fields."
    )
    dayfirst: bool = Field(
        True,
        description="Read ambiguous numeric dates as day-first (European) "
        "rather than month-first (US).",
    )
    rel_tolerance: float = Field(
        1e-6,
        ge=0.0,
        description="Relative tolerance for numeric comparison, used both when "
        "checking a value against its evidence and when scoring it against a "
        "hand-coded label. The default is tight on purpose -- it exists to "
        "absorb floating-point representation error, not disagreement. A loose "
        "tolerance silently accepts transposed digits: at 0.5%, a filing "
        "reporting 48,216.4 would accept a model answer of 48,126.4. Raise it "
        "only if your documents genuinely round the same figure inconsistently, "
        "and say so in the paper.",
    )
    abs_tolerance: float = Field(
        0.0,
        ge=0.0,
        description="Absolute tolerance, taken as the maximum with the relative "
        "one. Useful for fields where small integer differences are immaterial.",
    )
    examples: List[str] = Field(
        default_factory=list,
        description="Short worked examples shown to the model. Two or three "
        "well-chosen ones move accuracy more than any prompt rewording.",
    )

    @field_validator("name")
    @classmethod
    def _identifier(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned.isidentifier():
            raise ValueError(
                f"field name {v!r} is not a valid identifier; use letters, "
                f"digits and underscores, not starting with a digit"
            )
        return cleaned

    @model_validator(mode="after")
    def _check_consistency(self) -> "FieldSpec":
        if self.type == "enum" and not self.choices:
            raise ValueError(f"field {self.name!r} is an enum but declares no choices")
        if self.type != "enum" and self.choices:
            raise ValueError(
                f"field {self.name!r} declares choices but its type is {self.type!r}"
            )
        scales = {"units", "ones", "thousands", "millions", "billions", "percent"}
        if self.unit.lower() not in scales:
            raise ValueError(f"field {self.name!r} has unknown unit {self.unit!r}")
        if self.source_scale and self.source_scale.lower() not in scales:
            raise ValueError(
                f"field {self.name!r} has unknown source_scale {self.source_scale!r}"
            )
        return self

    @property
    def type_hint(self) -> str:
        """One-line description of the expected output format, for the prompt."""
        if self.type == "enum":
            return "exactly one of: " + ", ".join(repr(c) for c in self.choices)
        if self.type == "date":
            order = "day/month/year" if self.dayfirst else "month/day/year"
            return f"a date; copy it as written (numeric dates are read {order})"
        if self.type in {"number", "currency", "integer"}:
            unit = "" if self.unit in {"units", "ones"} else f", in {self.unit}"
            return f"a number{unit}; copy the figure as written including its scale word"
        if self.type == "percent":
            return "a percentage; copy it as written including the % sign"
        if self.type == "boolean":
            return "true or false"
        return "a short verbatim string from the document"


class ExtractionSchema(BaseModel):
    """A named, versioned set of fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(..., min_length=1, max_length=80)
    version: int = Field(1, ge=1)
    description: str = ""
    fields: List[FieldSpec] = Field(..., min_length=1)
    instructions: str = Field(
        "",
        description="Corpus-level context prepended to every prompt: what these "
        "documents are, what the study is about, house conventions.",
    )

    @model_validator(mode="after")
    def _unique_names(self) -> "ExtractionSchema":
        seen: Dict[str, int] = {}
        for f in self.fields:
            if f.name in seen:
                raise ValueError(f"duplicate field name {f.name!r}")
            seen[f.name] = 1
        return self

    # -- identity ------------------------------------------------------------

    def canonical(self) -> str:
        """Stable JSON rendering, used for hashing.

        Key order and float formatting are fixed so that a schema which is
        semantically unchanged hashes the same across machines and Python
        versions, even if the YAML was reformatted.
        """
        return json.dumps(
            self.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        )

    @property
    def hash(self) -> str:
        return hashlib.sha256(self.canonical().encode("utf-8")).hexdigest()

    @property
    def short_hash(self) -> str:
        return self.hash[:12]

    def field(self, name: str) -> FieldSpec:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(f"no field named {name!r} in schema {self.name!r}")

    @property
    def field_names(self) -> List[str]:
        return [f.name for f in self.fields]

    def subset(self, names: Sequence[str]) -> "ExtractionSchema":
        """A schema with only the named fields, for re-running one column."""
        chosen = [self.field(n) for n in names]
        return self.model_copy(update={"fields": chosen})

    def to_yaml(self) -> str:
        import yaml

        return yaml.safe_dump(
            self.model_dump(mode="json", exclude_defaults=True),
            sort_keys=False,
            allow_unicode=True,
        )


def load_schema(path: str | Path) -> ExtractionSchema:
    """Read and validate a schema file (``.yaml``, ``.yml`` or ``.json``).

    Raises:
        FileNotFoundError: if the path does not exist.
        ValueError: with a readable message if the file is malformed. Schema
            errors are reported before any document is parsed or any token is
            spent, which is the point of having a schema at all.
    """
    import yaml

    path = Path(path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"no such schema file: {path}")

    raw = path.read_text(encoding="utf-8")
    try:
        data: Any = (
            json.loads(raw) if path.suffix.lower() == ".json" else yaml.safe_load(raw)
        )
    except Exception as exc:  # pragma: no cover - depends on user input
        raise ValueError(f"{path.name} is not valid {path.suffix.lstrip('.')}: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: expected a mapping at the top level")

    try:
        return ExtractionSchema.model_validate(data)
    except Exception as exc:
        raise ValueError(f"{path.name}: {exc}") from exc
