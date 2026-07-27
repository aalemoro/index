"""Writing results out.

Three shapes, because three different people need this data.

**Wide CSV / XLSX** -- one row per document, one column per field, plus a page
and a status column for each. This is the analysis dataset; it goes straight
into Stata, R or pandas.

**Long provenance CSV** -- one row per extracted cell, carrying the evidence
quote, the character span and the grounding method. This is the audit trail. It
is what you hand a referee, a co-author, or yourself in eighteen months when
you need to know where a number came from.

**JSON** -- everything, including the cells that were rejected and why. This is
what the desktop app and any downstream tooling read.

Values that were not accepted are written as empty in the wide export and are
present, with their status, in the other two. Silently exporting an ungrounded
value into the analysis dataset would defeat the point of grounding it.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .extract import DocumentResult
from .schema import ExtractionSchema

__all__ = [
    "write_wide_csv",
    "write_long_csv",
    "write_json",
    "write_xlsx",
    "wide_rows",
    "long_rows",
]


def wide_rows(
    results: Sequence[DocumentResult], schema: ExtractionSchema
) -> List[Dict[str, Any]]:
    """One row per document: the analysis dataset."""
    rows: List[Dict[str, Any]] = []
    for result in results:
        row: Dict[str, Any] = {
            "document": result.document_name,
            "sha256": result.sha256,
            "pages": result.page_count,
        }
        for name in schema.field_names:
            cell = result.fields.get(name)
            row[name] = cell.value if cell and cell.accepted else None
            row[f"{name}__page"] = cell.page if cell and cell.accepted else None
            row[f"{name}__status"] = cell.status.value if cell else "missing"
        rows.append(row)
    return rows


def long_rows(
    results: Sequence[DocumentResult], schema: ExtractionSchema
) -> List[Dict[str, Any]]:
    """One row per cell: the audit trail."""
    rows: List[Dict[str, Any]] = []
    for result in results:
        for name in schema.field_names:
            cell = result.fields.get(name)
            if cell is None:
                continue
            span = cell.span
            grounding = cell.grounding
            rows.append(
                {
                    "document": result.document_name,
                    "sha256": result.sha256,
                    "field": name,
                    "status": cell.status.value,
                    "accepted": int(cell.accepted),
                    "value": cell.value,
                    "raw_value": cell.raw_value,
                    "page": cell.page,
                    "char_start": span[0] if span else None,
                    "char_end": span[1] if span else None,
                    "grounding_method": grounding.method if grounding else "",
                    "grounding_ratio": round(grounding.ratio, 4) if grounding else None,
                    "ambiguous": int(cell.ambiguous),
                    "evidence": _flatten(cell.evidence),
                    "source_text": _flatten(
                        grounding.span.text if grounding and grounding.span else ""
                    ),
                    "reason": cell.reason,
                }
            )
    return rows


def write_wide_csv(
    results: Sequence[DocumentResult], schema: ExtractionSchema, path: str | Path
) -> Path:
    return _write_csv(wide_rows(results, schema), path)


def write_long_csv(
    results: Sequence[DocumentResult], schema: ExtractionSchema, path: str | Path
) -> Path:
    return _write_csv(long_rows(results, schema), path)


def write_json(
    results: Sequence[DocumentResult], path: str | Path, *, manifest: Optional[dict] = None
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: Dict[str, Any] = {"results": [r.as_dict() for r in results]}
    if manifest is not None:
        payload["manifest"] = manifest
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return path


def write_xlsx(
    results: Sequence[DocumentResult], schema: ExtractionSchema, path: str | Path
) -> Path:
    """Workbook with a Data sheet, a Provenance sheet and a Summary sheet.

    The Provenance sheet is not decoration: an XLSX handed to a co-author who
    does not use the CLI still carries the evidence for every number in it.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    workbook = Workbook()
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1F2933")

    def render(sheet, rows: List[Dict[str, Any]], widths: Dict[str, int]) -> None:
        if not rows:
            return
        columns = list(rows[0].keys())
        sheet.append(columns)
        for index, name in enumerate(columns, start=1):
            cell = sheet.cell(row=1, column=index)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(vertical="center")
            sheet.column_dimensions[get_column_letter(index)].width = widths.get(name, 16)
        for row in rows:
            sheet.append([row.get(column) for column in columns])
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions

    data_sheet = workbook.active
    data_sheet.title = "Data"
    render(data_sheet, wide_rows(results, schema), {"document": 34, "sha256": 20})

    provenance = workbook.create_sheet("Provenance")
    render(
        provenance,
        long_rows(results, schema),
        {"document": 30, "sha256": 20, "evidence": 70, "source_text": 70, "reason": 40},
    )

    summary = workbook.create_sheet("Summary")
    counts: Dict[str, int] = {}
    for result in results:
        for status, count in result.status_counts().items():
            counts[status] = counts.get(status, 0) + count
    total = sum(counts.values()) or 1
    render(
        summary,
        [
            {"status": status, "cells": count, "share": round(count / total, 4)}
            for status, count in sorted(counts.items())
        ],
        {"status": 18, "cells": 10, "share": 10},
    )

    workbook.save(path)
    return path


def _write_csv(rows: Sequence[Dict[str, Any]], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return path
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return path


def _flatten(text: str) -> str:
    return " ".join(str(text or "").split())
