"""Shared test scaffolding.

The suite is written on the standard library's ``unittest`` and needs nothing
installed beyond Index's own runtime dependencies plus ``reportlab`` to render
the fixture PDFs. That is deliberate: a reader who clones the repository should
be able to prove it works with one command, not after resolving a test-only
dependency tree.

The fixture PDFs are rendered once per process into a temporary directory and
shared, since rendering them is by far the slowest thing the suite does.
"""

from __future__ import annotations

import atexit
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Dict, Optional

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from index.document import Document, load_document  # noqa: E402
from index.schema import ExtractionSchema  # noqa: E402

from . import fixtures as fx  # noqa: E402

_tmpdir: Optional[Path] = None
_pdfs: Optional[Dict[str, Path]] = None
_documents: Dict[str, Document] = {}
_schema: Optional[ExtractionSchema] = None


def _cleanup() -> None:
    if _tmpdir and _tmpdir.exists():
        shutil.rmtree(_tmpdir, ignore_errors=True)


def pdf_paths() -> Dict[str, Path]:
    """Render the fixture PDFs once, then reuse them."""
    global _tmpdir, _pdfs
    if _pdfs is None:
        _tmpdir = Path(tempfile.mkdtemp(prefix="index-tests-"))
        atexit.register(_cleanup)
        _pdfs = fx.build_all(_tmpdir)
    return _pdfs


def document(name: str) -> Document:
    """A parsed fixture document, cached by name."""
    if name not in _documents:
        _documents[name] = load_document(pdf_paths()[name])
    return _documents[name]


def documents():
    return [document("alpha_bank"), document("beta_holdings")]


def schema() -> ExtractionSchema:
    global _schema
    if _schema is None:
        _schema = ExtractionSchema.model_validate(yaml.safe_load(fx.FIXTURE_SCHEMA))
    return _schema


def truth() -> dict:
    return fx.GROUND_TRUTH
