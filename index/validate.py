"""Measuring how good the extraction actually is.

An extraction pipeline is a measurement instrument, and an instrument that has
not been calibrated against a hand-coded sample has an unknown error rate. In
applied finance and accounting work that is not a stylistic objection: a
referee will ask what the error rate is, and "the model is very capable" is not
an answer. This module produces the answer, in the form the question is
normally asked in.

The workflow is two commands.

``index sample`` draws a seeded random sample of extracted cells and writes a
CSV with blank columns for a human to fill in. Sampling is uniform over all
cells of a field -- including ones the model reported as absent -- so the
resulting estimates describe the whole column rather than only the part the
model felt confident about.

``index validate`` reads the completed CSV back and reports, per field:

* **Accuracy** with a Wilson score interval, the share of sampled cells where
  the model agrees with the human coder.
* **Detection precision, recall and F1**, treating the human as ground truth
  for whether the document states the field at all. These separate the two
  ways an extractor fails: reporting something that is not there, and missing
  something that is.
* **Cohen's kappa**, but only where it is defined -- on the presence/absence
  decision, and on the label choice for enum and boolean fields. Kappa is a
  chance-corrected agreement statistic for categorical ratings; reporting it
  for a continuous variable, as extraction papers sometimes do, is not
  meaningful and this module refuses to.
* **Cluster bootstrap confidence intervals**, resampling *documents* rather
  than cells. Cells drawn from the same filing are not independent -- a
  document with an unusual table layout tends to break several fields at once
  -- and a naive cell-level interval is therefore too narrow.

For continuous fields it additionally reports mean absolute error and the share
of matches within the field's declared tolerance.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import random
from dataclasses import dataclass, field as dc_field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .extract import DocumentResult, Status
from .schema import ExtractionSchema, FieldSpec
from .values import coerce

__all__ = [
    "SampleCell",
    "draw_sample",
    "write_sample_csv",
    "read_labels",
    "FieldValidation",
    "ValidationReport",
    "validate",
    "cohens_kappa",
    "wilson_interval",
    "cluster_bootstrap",
]

LABEL_COLUMNS = ("true_value", "true_absent", "coder_note")
CATEGORICAL_TYPES = frozenset({"enum", "boolean"})


# =============================================================================
# Statistics
# =============================================================================


def wilson_interval(successes: int, total: int, z: float = 1.96) -> Tuple[float, float]:
    """Wilson score interval for a proportion.

    Preferred over the normal approximation because validation samples are
    small and accuracy is usually near 1, exactly where the normal interval
    misbehaves (it can exceed 1, and it collapses to zero width at 100%).
    """
    if total <= 0:
        # Not (0, 0): an empty sample has no interval, and returning one that
        # renders as "0.000-0.000" reads like a precise estimate of zero.
        return (float("nan"), float("nan"))
    p = successes / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    margin = (
        z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    )
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def cohens_kappa(pairs: Sequence[Tuple[Any, Any]]) -> Tuple[float, float, float]:
    """Cohen's kappa for two raters over a shared label set.

    Returns ``(kappa, observed_agreement, expected_agreement)``.

    Two degenerate cases are handled explicitly rather than allowed to produce
    a misleading number. When every rating from both raters is the same label,
    expected agreement is 1 and kappa is undefined (0/0); this returns
    ``nan`` and the report says "undefined (no label variation)", which is the
    honest description of a sample where, say, every document really is
    unregulated. When observed agreement is below chance, kappa is negative and
    is reported as such.
    """
    n = len(pairs)
    if n == 0:
        return (float("nan"), float("nan"), float("nan"))

    labels = sorted({_key(a) for a, _ in pairs} | {_key(b) for _, b in pairs}, key=str)
    observed = sum(1 for a, b in pairs if _key(a) == _key(b)) / n

    marginal_a = {label: 0 for label in labels}
    marginal_b = {label: 0 for label in labels}
    for a, b in pairs:
        marginal_a[_key(a)] += 1
        marginal_b[_key(b)] += 1

    expected = sum(
        (marginal_a[label] / n) * (marginal_b[label] / n) for label in labels
    )

    if abs(1.0 - expected) < 1e-12:
        return (float("nan"), observed, expected)
    return ((observed - expected) / (1 - expected), observed, expected)


def _key(value: Any) -> str:
    if value is None:
        return "\x00absent"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip().lower()


def cluster_bootstrap(
    clusters: Sequence[Sequence[Any]],
    statistic: Callable[[Sequence[Any]], float],
    *,
    replications: int = 2000,
    seed: int = 20260727,
    alpha: float = 0.05,
) -> Tuple[float, float, int]:
    """Percentile bootstrap CI, resampling clusters with replacement.

    Args:
        clusters: observations grouped by document.
        statistic: computed on a flat list of observations.
        replications: bootstrap draws. 2000 is enough for a 95% percentile
            interval; more mainly buys stability in the third decimal.
        seed: fixed so the interval is reproducible. A bootstrap interval that
            changes between runs of the same script is a reporting hazard.

    Returns:
        ``(low, high, effective_replications)``. Replications on which the
        statistic is undefined (an empty resample, or kappa with no variation)
        are skipped and excluded from the count, so a narrow interval computed
        from few valid draws is visible rather than hidden.
    """
    if not clusters:
        return (float("nan"), float("nan"), 0)

    rng = random.Random(seed)
    n = len(clusters)
    estimates: List[float] = []

    for _ in range(replications):
        draw: List[Any] = []
        for _ in range(n):
            draw.extend(clusters[rng.randrange(n)])
        if not draw:
            continue
        try:
            value = statistic(draw)
        except (ZeroDivisionError, ValueError):
            continue
        if value is None or (isinstance(value, float) and math.isnan(value)):
            continue
        estimates.append(value)

    if len(estimates) < 20:
        return (float("nan"), float("nan"), len(estimates))

    estimates.sort()
    lo = estimates[int(math.floor((alpha / 2) * len(estimates)))]
    hi = estimates[min(len(estimates) - 1, int(math.ceil((1 - alpha / 2) * len(estimates))) - 1)]
    return (lo, hi, len(estimates))


# =============================================================================
# Sampling
# =============================================================================


@dataclass(frozen=True)
class SampleCell:
    """One cell drawn for hand coding."""

    cell_id: str
    document: str
    sha256: str
    field: str
    status: str
    model_value: str
    model_raw_value: str
    page: Optional[int]
    evidence: str
    source_snippet: str

    def as_row(self) -> Dict[str, str]:
        row = {
            "cell_id": self.cell_id,
            "document": self.document,
            "sha256": self.sha256[:16],
            "field": self.field,
            "model_status": self.status,
            "model_value": self.model_value,
            "model_raw_value": self.model_raw_value,
            "page": "" if self.page is None else str(self.page),
            "evidence": _clip(self.evidence, 400),
            "source_snippet": _clip(self.source_snippet, 400),
        }
        row.update({column: "" for column in LABEL_COLUMNS})
        return row


def cell_id(sha256: str, field: str) -> str:
    """Stable identifier for a (document, field) cell.

    Derived from content, so a labelling CSV cannot be silently misaligned by
    re-ordering rows or renaming files -- the id either matches a cell in the
    results or it does not.
    """
    return hashlib.sha256(f"{sha256}|{field}".encode("utf-8")).hexdigest()[:16]


def draw_sample(
    results: Sequence[DocumentResult],
    schema: ExtractionSchema,
    *,
    per_field: int = 50,
    seed: int = 20260727,
    fields: Optional[Sequence[str]] = None,
    documents_text: Optional[Dict[str, str]] = None,
) -> List[SampleCell]:
    """Draw a seeded random sample of cells, stratified by field.

    Sampling is uniform within a field over *all* cells, including those the
    model reported as absent. That is deliberate: a sample restricted to
    non-empty cells can measure precision but is structurally incapable of
    measuring recall, and an extractor that quietly drops a third of the
    observations will look excellent under it.
    """
    wanted = list(fields) if fields else schema.field_names
    rng = random.Random(seed)
    drawn: List[SampleCell] = []

    for name in wanted:
        pool = [
            (result, result.fields[name])
            for result in results
            if name in result.fields
        ]
        if not pool:
            continue
        # Sort before sampling so the draw depends only on the seed, not on
        # the order the filesystem happened to hand us the documents in.
        pool.sort(key=lambda item: item[0].sha256)
        take = min(per_field, len(pool))
        for result, cell in rng.sample(pool, take):
            # Prefer the surrounding context when the caller supplied the
            # document text; otherwise fall back to the span the grounder
            # already stored, so the coder always sees the passage rather than
            # an empty column.
            snippet = ""
            if documents_text and cell.span:
                text = documents_text.get(result.sha256, "")
                if text:
                    lo = max(0, cell.span[0] - 160)
                    hi = min(len(text), cell.span[1] + 160)
                    snippet = " ".join(text[lo:hi].split())
            if not snippet and cell.grounding and cell.grounding.span:
                snippet = " ".join(cell.grounding.span.text.split())
            drawn.append(
                SampleCell(
                    cell_id=cell_id(result.sha256, name),
                    document=result.document_name,
                    sha256=result.sha256,
                    field=name,
                    status=cell.status.value,
                    model_value="" if cell.value is None else str(cell.value),
                    model_raw_value=cell.raw_value,
                    page=cell.page,
                    evidence=cell.evidence,
                    source_snippet=snippet,
                )
            )

    drawn.sort(key=lambda c: (c.field, c.document))
    return drawn


def write_sample_csv(cells: Sequence[SampleCell], path: str | Path) -> Path:
    """Write the hand-coding sheet.

    The three blank columns are the coder's. ``true_absent`` is ``yes`` when
    the document does not state the field at all; ``coder_note`` is free text
    for the cases that turn into a footnote later.

    ``true_value`` is what the document actually says, **copied as written**,
    including its currency, separators and scale word. It is then parsed with
    exactly the same rules as the model's answer, which is what makes the
    comparison fair. Writing a pre-converted figure instead breaks that
    symmetry: under a schema declaring ``unit: millions`` and ``source_scale:
    thousands``, a bare ``48216.4`` means 48.2 million, not 48,216 million. The
    ``model_raw_value`` column shows the format expected, and the CLI repeats
    the instruction when it writes the sheet.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not cells:
        raise ValueError("nothing to sample: the results contain no cells")
    fieldnames = list(cells[0].as_row().keys())
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for cell in cells:
            writer.writerow(cell.as_row())
    return path


def read_labels(path: str | Path) -> Dict[str, Dict[str, str]]:
    """Read a completed hand-coding sheet, keyed by ``cell_id``.

    Rows with every label column blank are treated as not yet coded and are
    skipped, so a partially completed sheet still validates -- against the part
    that was coded, with the sample size adjusted accordingly.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"no such labels file: {path}")

    labels: Dict[str, Dict[str, str]] = {}
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in ("cell_id", *LABEL_COLUMNS) if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(
                f"{path.name} is missing required columns: {', '.join(missing)}. "
                f"Use the CSV produced by `index sample` without removing columns."
            )
        for row in reader:
            identifier = (row.get("cell_id") or "").strip()
            if not identifier:
                continue
            if not any((row.get(c) or "").strip() for c in LABEL_COLUMNS):
                continue
            labels[identifier] = row
    return labels


# =============================================================================
# Validation
# =============================================================================


@dataclass
class FieldValidation:
    """Validation results for one field."""

    field: str
    type: str
    n: int = 0
    correct: int = 0
    accuracy: float = float("nan")
    accuracy_ci: Tuple[float, float] = (float("nan"), float("nan"))
    accuracy_boot_ci: Tuple[float, float] = (float("nan"), float("nan"))
    detection_tp: int = 0
    detection_fp: int = 0
    detection_fn: int = 0
    detection_tn: int = 0
    precision: float = float("nan")
    recall: float = float("nan")
    f1: float = float("nan")
    presence_kappa: float = float("nan")
    label_kappa: Optional[float] = None
    label_kappa_ci: Tuple[float, float] = (float("nan"), float("nan"))
    kappa_note: str = ""
    mae: Optional[float] = None
    within_tolerance: Optional[float] = None
    numeric_pairs: int = 0
    bootstrap_draws: int = 0
    unparseable_labels: int = 0
    disagreements: List[Dict[str, Any]] = dc_field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "field": self.field,
            "type": self.type,
            "n": self.n,
            "correct": self.correct,
            "accuracy": _round(self.accuracy),
            "accuracy_wilson_ci": [_round(v) for v in self.accuracy_ci],
            "accuracy_cluster_bootstrap_ci": [_round(v) for v in self.accuracy_boot_ci],
            "detection": {
                "tp": self.detection_tp,
                "fp": self.detection_fp,
                "fn": self.detection_fn,
                "tn": self.detection_tn,
                "precision": _round(self.precision),
                "recall": _round(self.recall),
                "f1": _round(self.f1),
            },
            "presence_kappa": _round(self.presence_kappa),
            "label_kappa": _round(self.label_kappa) if self.label_kappa is not None else None,
            "label_kappa_ci": [_round(v) for v in self.label_kappa_ci],
            "kappa_note": self.kappa_note,
            "mae": _round(self.mae) if self.mae is not None else None,
            "within_tolerance": _round(self.within_tolerance)
            if self.within_tolerance is not None
            else None,
            "numeric_pairs": self.numeric_pairs,
            "bootstrap_draws": self.bootstrap_draws,
            "unparseable_labels": self.unparseable_labels,
            "disagreements": self.disagreements[:20],
        }


@dataclass
class ValidationReport:
    """The full validation, ready to become a table in an appendix."""

    created_at: str
    schema_name: str
    schema_hash: str
    run_id: str
    n_labelled: int
    n_documents: int
    fields: List[FieldValidation] = dc_field(default_factory=list)
    overall_accuracy: float = float("nan")
    overall_accuracy_ci: Tuple[float, float] = (float("nan"), float("nan"))
    bootstrap_replications: int = 0
    seed: int = 0

    def as_dict(self) -> dict:
        return {
            "created_at": self.created_at,
            "schema": {"name": self.schema_name, "hash": self.schema_hash},
            "run_id": self.run_id,
            "n_labelled": self.n_labelled,
            "n_documents": self.n_documents,
            "seed": self.seed,
            "bootstrap_replications": self.bootstrap_replications,
            "overall": {
                "accuracy": _round(self.overall_accuracy),
                "wilson_ci": [_round(v) for v in self.overall_accuracy_ci],
            },
            "fields": [f.as_dict() for f in self.fields],
        }

    def to_json(self) -> str:
        return json.dumps(self.as_dict(), indent=2, ensure_ascii=False)

    def to_markdown(self) -> str:
        return _render_markdown(self)


def validate(
    results: Sequence[DocumentResult],
    labels: Dict[str, Dict[str, str]],
    schema: ExtractionSchema,
    *,
    run_id: str = "",
    seed: int = 20260727,
    replications: int = 2000,
) -> ValidationReport:
    """Score model output against hand labels.

    Args:
        results: the extraction results the sample was drawn from.
        labels: the completed sheet, from :func:`read_labels`.
        schema: the schema used, for field types and tolerances.
        run_id: the manifest run id, recorded in the report.
        seed: bootstrap seed.
        replications: bootstrap draws.
    """
    by_cell: Dict[str, Tuple[DocumentResult, Any]] = {}
    for result in results:
        for name, cell in result.fields.items():
            by_cell[cell_id(result.sha256, name)] = (result, cell)

    field_reports: List[FieldValidation] = []
    overall_correct = 0
    overall_n = 0
    documents_seen: set[str] = set()

    for spec in schema.fields:
        observations = _observations_for_field(spec, labels, by_cell)
        if not observations:
            continue
        documents_seen.update(o["sha256"] for o in observations)
        report = _score_field(spec, observations, seed=seed, replications=replications)
        field_reports.append(report)
        overall_correct += report.correct
        overall_n += report.n

    accuracy = overall_correct / overall_n if overall_n else float("nan")

    return ValidationReport(
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        schema_name=schema.name,
        schema_hash=schema.hash,
        run_id=run_id,
        n_labelled=overall_n,
        n_documents=len(documents_seen),
        fields=field_reports,
        overall_accuracy=accuracy,
        overall_accuracy_ci=wilson_interval(overall_correct, overall_n),
        bootstrap_replications=replications,
        seed=seed,
    )


def _observations_for_field(
    spec: FieldSpec,
    labels: Dict[str, Dict[str, str]],
    by_cell: Dict[str, Tuple[DocumentResult, Any]],
) -> List[Dict[str, Any]]:
    observations: List[Dict[str, Any]] = []
    for identifier, row in labels.items():
        entry = by_cell.get(identifier)
        if entry is None:
            continue
        result, cell = entry
        if cell.name != spec.name:
            continue

        human_absent = _truthy(row.get("true_absent"))
        human_raw = (row.get("true_value") or "").strip()
        if not human_absent and not human_raw:
            continue  # coder skipped this cell
        if human_absent and human_raw:
            # The row says both "not stated" and "here is what it says".
            # Silently picking one would hide a coding error in a sheet whose
            # whole purpose is to be ground truth.
            unparseable_row = True
        else:
            unparseable_row = False

        human_value = None
        unparseable = unparseable_row
        if not human_absent and not unparseable:
            parsed = coerce(human_raw, spec)
            if parsed.ok:
                human_value = parsed.value
            else:
                # The coder wrote something the field's own type cannot read.
                # Falling back to the raw string is not safe: for a boolean
                # field, `bool("material uncertainty disclosed")` is True, so a
                # coding error would silently be scored as agreement with a
                # model that said True. Such cells are excluded from the
                # estimates and counted, so the report shows how many there
                # were rather than absorbing them.
                unparseable = True

        model_value = cell.value if cell.accepted else None

        observations.append(
            {
                "cell_id": identifier,
                "sha256": result.sha256,
                "document": result.document_name,
                "model_value": model_value,
                "model_status": cell.status.value,
                "human_value": human_value,
                "human_absent": human_absent,
                "human_raw": human_raw,
                "unparseable": unparseable,
                "note": (row.get("coder_note") or "").strip(),
            }
        )
    return observations


def _score_field(
    spec: FieldSpec,
    all_observations: Sequence[Dict[str, Any]],
    *,
    seed: int,
    replications: int,
) -> FieldValidation:
    unparseable = [o for o in all_observations if o["unparseable"]]
    observations = [o for o in all_observations if not o["unparseable"]]

    report = FieldValidation(field=spec.name, type=spec.type, n=len(observations))
    report.unparseable_labels = len(unparseable)
    if not observations:
        return report

    for observation in observations:
        observation["correct"] = _agrees(
            observation["model_value"], observation["human_value"], spec
        )

    report.correct = sum(1 for o in observations if o["correct"])
    report.accuracy = report.correct / report.n if report.n else float("nan")
    report.accuracy_ci = wilson_interval(report.correct, report.n)

    clusters = _cluster(observations)
    lo, hi, draws = cluster_bootstrap(
        clusters,
        lambda draw: sum(1 for o in draw if o["correct"]) / len(draw),
        replications=replications,
        seed=seed,
    )
    report.accuracy_boot_ci = (lo, hi)
    report.bootstrap_draws = draws

    # -- detection ----------------------------------------------------------
    for observation in observations:
        model_present = observation["model_value"] is not None
        human_present = not observation["human_absent"]
        if model_present and human_present:
            report.detection_tp += 1
        elif model_present and not human_present:
            report.detection_fp += 1
        elif not model_present and human_present:
            report.detection_fn += 1
        else:
            report.detection_tn += 1

    tp, fp, fn = report.detection_tp, report.detection_fp, report.detection_fn
    report.precision = tp / (tp + fp) if (tp + fp) else float("nan")
    report.recall = tp / (tp + fn) if (tp + fn) else float("nan")
    if not math.isnan(report.precision) and not math.isnan(report.recall):
        denominator = report.precision + report.recall
        report.f1 = (
            2 * report.precision * report.recall / denominator if denominator else 0.0
        )

    presence_pairs = [
        (o["model_value"] is not None, not o["human_absent"]) for o in observations
    ]
    report.presence_kappa, _, _ = cohens_kappa(presence_pairs)

    # -- label agreement, where kappa is meaningful --------------------------
    if spec.type in CATEGORICAL_TYPES:
        # Restricted to cells where both raters reported a value. Including
        # absences would fold the presence decision back into the statistic,
        # and the number reported as "label kappa" would silently be a mixture
        # of two different agreements -- collapsing to presence kappa whenever
        # the present cells happen to share one label.
        labelled = [
            o for o in observations
            if o["model_value"] is not None and not o["human_absent"]
        ]
        if len(labelled) < 2:
            report.kappa_note = (
                "label kappa not reported: fewer than two cells where both the "
                "model and the coder recorded a label"
            )
        else:
            pairs = [(o["model_value"], o["human_value"]) for o in labelled]
            kappa, _, _ = cohens_kappa(pairs)
            report.label_kappa = kappa
            if math.isnan(kappa):
                report.kappa_note = (
                    "label kappa undefined: every rating falls in a single "
                    "category, so chance agreement is 1"
                )
            else:
                label_clusters = _cluster(labelled)
                klo, khi, _ = cluster_bootstrap(
                    label_clusters,
                    lambda draw: cohens_kappa(
                        [(o["model_value"], o["human_value"]) for o in draw]
                    )[0],
                    replications=replications,
                    seed=seed,
                )
                report.label_kappa_ci = (klo, khi)
    else:
        report.kappa_note = (
            f"label kappa not reported: {spec.type} is not a categorical rating, "
            f"so chance-corrected agreement is not defined over its value space. "
            f"Presence kappa above is defined and is reported."
        )

    # -- continuous diagnostics ---------------------------------------------
    if spec.type in {"number", "integer", "currency", "percent"}:
        # Both statistics are computed over the same population: cells where
        # the model and the coder each reported a number. Absent-vs-absent
        # agreements belong in `accuracy`, not here -- including them would
        # make `within_tolerance` a copy of `accuracy` with a misleading name.
        numeric = [
            (float(o["model_value"]), float(o["human_value"]))
            for o in observations
            if isinstance(o["model_value"], (int, float))
            and isinstance(o["human_value"], (int, float))
            and not isinstance(o["model_value"], bool)
            and not isinstance(o["human_value"], bool)
        ]
        if numeric:
            report.mae = sum(abs(a - b) for a, b in numeric) / len(numeric)
            within = sum(1 for a, b in numeric if _agrees(a, b, spec))
            report.within_tolerance = within / len(numeric)
            report.numeric_pairs = len(numeric)

    report.disagreements = [
        {
            "document": o["document"],
            "model_value": o["model_value"],
            "model_status": o["model_status"],
            "human_value": o["human_value"] if not o["human_absent"] else None,
            "human_absent": o["human_absent"],
            "note": o["note"],
        }
        for o in observations
        if not o["correct"]
    ]
    return report


def _agrees(model_value: Any, human_value: Any, spec: FieldSpec) -> bool:
    """Do the model and the coder agree on this cell?

    Absent-vs-absent counts as agreement: correctly reporting that a filing
    does not disclose something is a right answer, and a metric that ignored it
    would reward an extractor that always returns a guess.
    """
    if model_value is None and human_value is None:
        return True
    if model_value is None or human_value is None:
        return False

    if spec.type in {"number", "integer", "currency", "percent"}:
        try:
            a, b = float(model_value), float(human_value)
        except (TypeError, ValueError):
            return str(model_value).strip() == str(human_value).strip()
        tolerance = max(abs(b) * spec.rel_tolerance, spec.abs_tolerance)
        return abs(a - b) <= tolerance

    if spec.type == "boolean":
        return bool(model_value) is bool(human_value)

    return _key(model_value) == _key(human_value)


def _cluster(observations: Sequence[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """Group observations by document, for the cluster bootstrap."""
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for observation in observations:
        buckets.setdefault(observation["sha256"], []).append(observation)
    return [buckets[key] for key in sorted(buckets)]


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in {"1", "y", "yes", "true", "t", "si", "sì", "x"}


def _clip(text: str, limit: int) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: limit - 3] + "..."


def _round(value: Optional[float], digits: int = 4) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    return round(float(value), digits)


def _fmt(value: Optional[float], digits: int = 3) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "--"
    return f"{value:.{digits}f}"


def _render_markdown(report: ValidationReport) -> str:
    lines: List[str] = [
        f"# Validation report -- {report.schema_name}",
        "",
        f"- Schema hash: `{report.schema_hash[:16]}`",
        f"- Run: `{report.run_id or 'n/a'}`",
        f"- Hand-coded cells: **{report.n_labelled}** across **{report.n_documents}** documents",
        f"- Generated: {report.created_at}",
        f"- Bootstrap: {report.bootstrap_replications} document-clustered replications, seed {report.seed}",
        "",
        "## Overall",
        "",
        f"Accuracy **{_fmt(report.overall_accuracy)}** "
        f"(95% Wilson CI {_fmt(report.overall_accuracy_ci[0])}-{_fmt(report.overall_accuracy_ci[1])})",
        "",
        "## By field",
        "",
        "| Field | Type | n | Accuracy | 95% CI (cluster) | Precision | Recall | F1 | Presence kappa | Label kappa |",
        "|---|---|---:|---:|---|---:|---:|---:|---:|---:|",
    ]

    for f in report.fields:
        label_kappa = (
            _fmt(f.label_kappa) if f.label_kappa is not None else "n/a"
        )
        lines.append(
            f"| `{f.field}` | {f.type} | {f.n} | {_fmt(f.accuracy)} | "
            f"{_fmt(f.accuracy_boot_ci[0])}-{_fmt(f.accuracy_boot_ci[1])} | "
            f"{_fmt(f.precision)} | {_fmt(f.recall)} | {_fmt(f.f1)} | "
            f"{_fmt(f.presence_kappa)} | {label_kappa} |"
        )

    lines += ["", "## Notes", ""]
    for f in report.fields:
        if f.kappa_note:
            lines.append(f"- `{f.field}`: {f.kappa_note}")
        if f.unparseable_labels:
            lines.append(
                f"- `{f.field}`: {f.unparseable_labels} label(s) could not be read as "
                f"{f.type} and were excluded. Check those rows in the coding sheet."
            )
        if f.bootstrap_draws and f.bootstrap_draws < 100:
            lines.append(
                f"- `{f.field}`: the bootstrap interval rests on only "
                f"{f.bootstrap_draws} valid replications; treat it as indicative."
            )
    lines.append(
        "- Absent-vs-absent cells count as agreement: correctly reporting a "
        "non-disclosure is a correct answer."
    )
    lines.append(
        "- Confidence intervals resample documents, not cells, because cells "
        "within a document are not independent."
    )

    continuous = [f for f in report.fields if f.mae is not None]
    if continuous:
        lines += [
            "", "## Numeric error", "",
            "Computed over cells where both the model and the coder reported a "
            "number, so these are not the same denominator as accuracy above.",
            "",
            "| Field | n | MAE | Within tolerance |", "|---|---:|---:|---:|",
        ]
        for f in continuous:
            lines.append(
                f"| `{f.field}` | {f.numeric_pairs} | {_fmt(f.mae)} | "
                f"{_fmt(f.within_tolerance)} |"
            )

    disagreeing = [f for f in report.fields if f.disagreements]
    if disagreeing:
        lines += ["", "## Disagreements", ""]
        for f in disagreeing:
            lines.append(f"### `{f.field}` ({len(f.disagreements)})")
            lines.append("")
            lines.append("| Document | Model | Status | Coder | Note |")
            lines.append("|---|---|---|---|---|")
            for d in f.disagreements[:20]:
                human = "(absent)" if d["human_absent"] else d["human_value"]
                model = "(absent)" if d["model_value"] is None else d["model_value"]
                lines.append(
                    f"| {d['document']} | {model} | {d['model_status']} | "
                    f"{human} | {_clip(d['note'], 80)} |"
                )
            if len(f.disagreements) > 20:
                lines.append("")
                lines.append(f"_{len(f.disagreements) - 20} further disagreements in the JSON report._")
            lines.append("")

    return "\n".join(lines) + "\n"
