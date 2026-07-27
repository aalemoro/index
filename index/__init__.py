"""Index -- auditable data extraction from financial and regulatory documents.

Index turns PDFs into a dataset you can defend. Every extracted value carries
the passage it came from, verified to exist in the source document at a
specific page and character offset; every run carries a manifest recording the
schema, the model and the settings that produced it; and every column can be
calibrated against a hand-coded sample with the agreement statistics a referee
will ask for.

Typical use::

    from index import load_document, load_schema, Extractor, build_backend

    schema = load_schema("schemas/bank_disclosures.yaml")
    backend = build_backend("nim", "meta/llama-3.3-70b-instruct")
    extractor = Extractor(schema, backend)

    result = extractor.extract(load_document("filings/annual_report.pdf"))
    for name, cell in result.fields.items():
        if cell.accepted:
            print(name, cell.value, cell.cite(result.document_name))

See ``index --help`` for the command-line interface, and docs/METHODOLOGY.md
for what the pipeline does and does not establish.
"""

from __future__ import annotations

__version__ = "1.0.0"
__author__ = "Alessandro Gaudio"
__license__ = "MIT"

from .backends import build_backend  # noqa: E402
from .document import Document, Page, Segment, load_document  # noqa: E402
from .extract import (  # noqa: E402
    DocumentResult,
    Extractor,
    ExtractionSettings,
    FieldResult,
    Status,
)
from .grounding import Grounder, GroundingResult, Span  # noqa: E402
from .manifest import RunManifest  # noqa: E402
from .schema import ExtractionSchema, FieldSpec, load_schema  # noqa: E402
from .validate import ValidationReport, draw_sample, validate  # noqa: E402

__all__ = [
    "__version__",
    "Document",
    "DocumentResult",
    "ExtractionSchema",
    "ExtractionSettings",
    "Extractor",
    "FieldResult",
    "FieldSpec",
    "Grounder",
    "GroundingResult",
    "Page",
    "RunManifest",
    "Segment",
    "Span",
    "Status",
    "ValidationReport",
    "build_backend",
    "draw_sample",
    "load_document",
    "load_schema",
    "validate",
]
