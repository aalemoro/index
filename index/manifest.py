"""The run manifest: what makes an extraction replicable.

Every ``index extract`` writes a manifest alongside its output. It records the
inputs by content hash, the schema by content hash, the exact model and
sampling parameters, the prompt version, the retrieval settings, the library
version and the resulting status distribution.

The purpose is narrow and practical. Six months after a run, the questions that
get asked are: which files were these, which definition of the variable was
used, which model, at what temperature, and how many cells were accepted. A
manifest answers all five from one JSON file. Without one, a language-model
extraction is not a measurement; it is an anecdote.

Note what the manifest does *not* claim. It does not assert that re-running
will produce identical output -- hosted models are not deterministic even at
temperature 0, and pretending otherwise would be worse than useless. It records
enough to detect when output has changed and to say precisely what differed.
For bitwise reproducibility you need the raw model responses. ``RunManifest``
accepts a ``responses_path`` and hashes the file, but the command-line interface
does not yet write one -- see the roadmap. Until it does, ``responses_hash`` is
null and the manifest documents the configuration, not the output.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import platform
import socket
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import __version__
from .backends.base import BackendInfo
from .extract import DocumentResult, ExtractionSettings
from .prompts import prompt_version
from .schema import ExtractionSchema

__all__ = ["RunManifest", "InputRecord", "write_manifest", "load_manifest", "compare"]


@dataclass(frozen=True)
class InputRecord:
    """One input file, identified by content rather than by name."""

    name: str
    path: str
    sha256: str
    pages: int
    bytes: int

    @classmethod
    def from_result(cls, result: DocumentResult) -> "InputRecord":
        size = 0
        try:
            size = Path(result.document_path).stat().st_size
        except OSError:
            pass
        return cls(
            name=result.document_name,
            path=result.document_path,
            sha256=result.sha256,
            pages=result.page_count,
            bytes=size,
        )


@dataclass
class RunManifest:
    """A complete, self-describing record of one extraction run."""

    run_id: str
    created_at: str
    index_version: str
    schema_name: str
    schema_version: int
    schema_hash: str
    schema_canonical: str
    prompt_version: str
    backend: Dict[str, Any]
    settings: Dict[str, Any]
    inputs: List[Dict[str, Any]] = field(default_factory=list)
    environment: Dict[str, Any] = field(default_factory=dict)
    totals: Dict[str, Any] = field(default_factory=dict)
    status_counts: Dict[str, int] = field(default_factory=dict)
    per_field: Dict[str, Dict[str, int]] = field(default_factory=dict)
    responses_hash: Optional[str] = None
    notes: str = ""

    # -- construction --------------------------------------------------------

    @classmethod
    def build(
        cls,
        *,
        schema: ExtractionSchema,
        backend_info: BackendInfo,
        settings: ExtractionSettings,
        results: Sequence[DocumentResult],
        responses_path: Optional[Path] = None,
        notes: str = "",
        include_user: bool = False,
    ) -> "RunManifest":
        """Assemble a manifest from a finished run.

        Args:
            include_user: record the operating-system username and hostname.
                Off by default: a manifest is meant to be committed to a public
                repository, and a username is personal data that adds nothing
                to replication.
        """
        created = datetime.now(timezone.utc)
        inputs = [asdict(InputRecord.from_result(r)) for r in results]

        status_counts: Dict[str, int] = {}
        per_field: Dict[str, Dict[str, int]] = {}
        for result in results:
            for name, cell in result.fields.items():
                status_counts[cell.status.value] = status_counts.get(cell.status.value, 0) + 1
                bucket = per_field.setdefault(name, {})
                bucket[cell.status.value] = bucket.get(cell.status.value, 0) + 1

        totals = {
            "documents": len(results),
            "fields_per_document": len(schema.fields),
            "cells": sum(len(r.fields) for r in results),
            "accepted": sum(r.accepted_count for r in results),
            "needs_review": sum(r.review_count for r in results),
            "prompt_tokens": sum(r.prompt_tokens for r in results),
            "completion_tokens": sum(r.completion_tokens for r in results),
            "calls": sum(r.calls for r in results),
            "seconds": round(sum(r.seconds for r in results), 2),
            "documents_with_errors": sum(1 for r in results if r.errors),
            "json_repairs": sum(len(r.json_repairs) for r in results),
        }
        totals["acceptance_rate"] = (
            round(totals["accepted"] / totals["cells"], 4) if totals["cells"] else 0.0
        )

        environment: Dict[str, Any] = {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "machine": platform.machine(),
        }
        if include_user:
            try:
                environment["user"] = getpass.getuser()
                environment["host"] = socket.gethostname()
            except Exception:  # pragma: no cover - platform dependent
                pass

        seed = f"{schema.hash}|{backend_info.fingerprint}|{created.isoformat()}"
        run_id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]

        return cls(
            run_id=run_id,
            created_at=created.isoformat(timespec="seconds"),
            index_version=__version__,
            schema_name=schema.name,
            schema_version=schema.version,
            schema_hash=schema.hash,
            schema_canonical=schema.canonical(),
            prompt_version=prompt_version(),
            backend=backend_info.as_dict(),
            settings=settings.as_dict(),
            inputs=inputs,
            environment=environment,
            totals=totals,
            status_counts=dict(sorted(status_counts.items())),
            per_field=per_field,
            responses_hash=_hash_file(responses_path) if responses_path else None,
            notes=notes,
        )

    # -- serialisation -------------------------------------------------------

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(asdict(self), indent=indent, sort_keys=False, ensure_ascii=False)

    def summary(self) -> str:
        """A few lines suitable for printing at the end of a run."""
        t = self.totals
        lines = [
            f"run {self.run_id}  schema {self.schema_name} v{self.schema_version} "
            f"({self.schema_hash[:12]})",
            f"model {self.backend.get('provider')}:{self.backend.get('model')} "
            f"T={self.backend.get('temperature')}",
            f"{t.get('documents', 0)} documents, {t.get('cells', 0)} cells, "
            f"{t.get('accepted', 0)} accepted "
            f"({t.get('acceptance_rate', 0.0) * 100:.1f}%)",
        ]
        if t.get("needs_review"):
            lines.append(f"{t['needs_review']} cells need review")
        return "\n".join(lines)


def write_manifest(manifest: RunManifest, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(manifest.to_json(), encoding="utf-8")
    return path


def load_manifest(path: str | Path) -> RunManifest:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return RunManifest(**data)


def compare(left: RunManifest, right: RunManifest) -> List[str]:
    """Human-readable differences between two runs.

    Used by ``index compare`` to answer "why did the numbers change?" -- the
    answer is nearly always one of these five lines, and finding it by eye in
    two 300-line JSON files is exactly the kind of tedium that leads to it
    being skipped.
    """
    diffs: List[str] = []
    if left.schema_hash != right.schema_hash:
        diffs.append(
            f"schema differs: {left.schema_name} v{left.schema_version} "
            f"({left.schema_hash[:12]}) vs {right.schema_name} "
            f"v{right.schema_version} ({right.schema_hash[:12]})"
        )
    if left.backend.get("model") != right.backend.get("model"):
        diffs.append(
            f"model differs: {left.backend.get('model')} vs {right.backend.get('model')}"
        )
    for key in ("temperature", "top_p", "seed", "max_tokens"):
        if left.backend.get(key) != right.backend.get(key):
            diffs.append(
                f"backend.{key} differs: {left.backend.get(key)} vs {right.backend.get(key)}"
            )
    if left.prompt_version != right.prompt_version:
        diffs.append(
            f"prompt differs: {left.prompt_version} vs {right.prompt_version} "
            f"(index.prompts was edited between these runs)"
        )
    for key, value in left.settings.items():
        other = right.settings.get(key)
        if value != other:
            diffs.append(f"settings.{key} differs: {value} vs {other}")

    left_inputs = {i["sha256"] for i in left.inputs}
    right_inputs = {i["sha256"] for i in right.inputs}
    if left_inputs != right_inputs:
        only_left = len(left_inputs - right_inputs)
        only_right = len(right_inputs - left_inputs)
        diffs.append(
            f"inputs differ: {only_left} only in the first run, "
            f"{only_right} only in the second"
        )

    if not diffs:
        rate_l = left.totals.get("acceptance_rate", 0.0)
        rate_r = right.totals.get("acceptance_rate", 0.0)
        if abs(rate_l - rate_r) > 1e-9:
            diffs.append(
                f"configuration is identical but acceptance differs: "
                f"{rate_l:.4f} vs {rate_r:.4f} -- this is model non-determinism, "
                f"not a configuration change"
            )
        else:
            diffs.append("no differences found")
    return diffs


def _hash_file(path: Optional[Path]) -> Optional[str]:
    if not path or not Path(path).is_file():
        return None
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
