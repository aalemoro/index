"""The validation harness.

Two things are being tested. The statistics must be correct -- these are
numbers that go into a paper, and a wrong kappa is worse than no kappa. And the
harness must be honest about its own limits: refusing to report a statistic
that is undefined, counting a correctly-reported absence as correct, and
clustering its confidence intervals by document.

The statistical functions are checked against values computed by hand from
the textbook formulae rather than against the implementation's own output.
"""

from __future__ import annotations

import csv
import json
import math
import tempfile
import unittest
from pathlib import Path

from . import support
from index.backends import ScriptedBackend
from index.extract import Extractor
from index.validate import (
    cell_id,
    cluster_bootstrap,
    cohens_kappa,
    draw_sample,
    read_labels,
    validate,
    wilson_interval,
    write_sample_csv,
)


class TestWilsonInterval(unittest.TestCase):
    def test_known_value(self):
        # Textbook example: 9 successes in 10 trials, 95% Wilson interval.
        low, high = wilson_interval(9, 10)
        self.assertAlmostEqual(low, 0.5958, places=3)
        self.assertAlmostEqual(high, 0.9821, places=3)

    def test_interval_contains_the_point_estimate(self):
        for successes, total in [(1, 10), (5, 10), (9, 10), (50, 100)]:
            with self.subTest(k=successes, n=total):
                low, high = wilson_interval(successes, total)
                self.assertLessEqual(low, successes / total)
                self.assertGreaterEqual(high, successes / total)

    def test_perfect_score_still_has_width(self):
        """Unlike the normal approximation, which collapses to a point."""
        low, high = wilson_interval(20, 20)
        self.assertLess(low, 1.0)
        self.assertEqual(high, 1.0)

    def test_stays_inside_the_unit_interval(self):
        for successes, total in [(0, 5), (5, 5), (1, 3)]:
            low, high = wilson_interval(successes, total)
            self.assertGreaterEqual(low, 0.0)
            self.assertLessEqual(high, 1.0)

    def test_empty_sample_has_no_interval(self):
        # Not (0, 0). An empty sample has no interval, and one that renders as
        # "0.000-0.000" reads like a precise estimate of zero.
        low, high = wilson_interval(0, 0)
        self.assertTrue(math.isnan(low))
        self.assertTrue(math.isnan(high))

    def test_wider_for_smaller_samples(self):
        narrow = wilson_interval(90, 100)
        wide = wilson_interval(9, 10)
        self.assertLess(narrow[1] - narrow[0], wide[1] - wide[0])


class TestCohensKappa(unittest.TestCase):
    def test_perfect_agreement(self):
        pairs = [("a", "a"), ("b", "b"), ("a", "a"), ("b", "b")]
        kappa, observed, _ = cohens_kappa(pairs)
        self.assertAlmostEqual(kappa, 1.0)
        self.assertAlmostEqual(observed, 1.0)

    def test_worked_example(self):
        # 2x2 table: 20 both-yes, 5 rater-A-only, 10 rater-B-only, 15 both-no.
        # po = 35/50 = 0.70
        # pe = (25/50)(30/50) + (25/50)(20/50) = 0.30 + 0.20 = 0.50
        # kappa = (0.70 - 0.50) / (1 - 0.50) = 0.40
        pairs = (
            [("yes", "yes")] * 20
            + [("yes", "no")] * 5
            + [("no", "yes")] * 10
            + [("no", "no")] * 15
        )
        kappa, observed, expected = cohens_kappa(pairs)
        self.assertAlmostEqual(observed, 0.70)
        self.assertAlmostEqual(expected, 0.50)
        self.assertAlmostEqual(kappa, 0.40)

    def test_chance_agreement_gives_zero(self):
        # Independent raters each choosing "a" half the time.
        pairs = [("a", "a"), ("a", "b"), ("b", "a"), ("b", "b")]
        kappa, _, _ = cohens_kappa(pairs)
        self.assertAlmostEqual(kappa, 0.0)

    def test_systematic_disagreement_is_negative(self):
        pairs = [("a", "b")] * 5 + [("b", "a")] * 5
        kappa, _, _ = cohens_kappa(pairs)
        self.assertLess(kappa, 0.0)

    def test_no_label_variation_is_undefined_not_perfect(self):
        """The case that silently produces a bogus 1.0 in naive code."""
        pairs = [("yes", "yes")] * 30
        kappa, observed, expected = cohens_kappa(pairs)
        self.assertTrue(math.isnan(kappa))
        self.assertAlmostEqual(observed, 1.0)
        self.assertAlmostEqual(expected, 1.0)

    def test_empty_input_is_undefined(self):
        kappa, _, _ = cohens_kappa([])
        self.assertTrue(math.isnan(kappa))

    def test_absence_is_a_label(self):
        pairs = [(None, None)] * 5 + [("x", "x")] * 5
        kappa, _, _ = cohens_kappa(pairs)
        self.assertAlmostEqual(kappa, 1.0)

    def test_labels_are_compared_case_insensitively(self):
        kappa, observed, _ = cohens_kappa([("KPMG", "kpmg")] * 4 + [("PwC", "PwC")] * 4)
        self.assertAlmostEqual(observed, 1.0)


class TestClusterBootstrap(unittest.TestCase):
    def test_recovers_a_known_proportion(self):
        clusters = [[{"ok": 1}] * 8 + [{"ok": 0}] * 2 for _ in range(30)]
        low, high, n = cluster_bootstrap(
            clusters,
            lambda draw: sum(o["ok"] for o in draw) / len(draw),
            replications=500,
        )
        self.assertGreater(n, 400)
        self.assertLessEqual(low, 0.8)
        self.assertGreaterEqual(high, 0.8)

    def test_is_reproducible_for_a_fixed_seed(self):
        clusters = [[{"ok": i % 3 != 0}] * 4 for i in range(20)]
        statistic = lambda draw: sum(bool(o["ok"]) for o in draw) / len(draw)
        first = cluster_bootstrap(clusters, statistic, replications=300, seed=7)
        second = cluster_bootstrap(clusters, statistic, replications=300, seed=7)
        self.assertEqual(first, second)

    def test_different_seeds_give_different_draws(self):
        clusters = [[{"ok": i % 3 != 0}] * 4 for i in range(20)]
        statistic = lambda draw: sum(bool(o["ok"]) for o in draw) / len(draw)
        first = cluster_bootstrap(clusters, statistic, replications=300, seed=1)
        second = cluster_bootstrap(clusters, statistic, replications=300, seed=2)
        self.assertNotEqual(first, second)

    def test_clustered_interval_is_wider_than_a_naive_one(self):
        """The reason for clustering: cells within a document covary."""
        # Ten documents, each internally perfectly consistent -- either all its
        # cells are right or all are wrong. Treating cells as independent would
        # claim far more precision than the data supports.
        clusters = [[{"ok": i < 7}] * 10 for i in range(10)]
        statistic = lambda draw: sum(bool(o["ok"]) for o in draw) / len(draw)
        low, high, _ = cluster_bootstrap(clusters, statistic, replications=1000)
        clustered_width = high - low

        flat = [[observation] for cluster in clusters for observation in cluster]
        flow, fhigh, _ = cluster_bootstrap(flat, statistic, replications=1000)
        self.assertGreater(clustered_width, fhigh - flow)

    def test_no_clusters(self):
        low, high, n = cluster_bootstrap([], lambda draw: 1.0)
        self.assertTrue(math.isnan(low))
        self.assertEqual(n, 0)

    def test_undefined_statistic_is_skipped_not_counted(self):
        clusters = [[{"ok": True}] for _ in range(10)]
        low, high, n = cluster_bootstrap(
            clusters, lambda draw: float("nan"), replications=100
        )
        self.assertEqual(n, 0)
        self.assertTrue(math.isnan(low))


# =============================================================================
# The harness end to end
# =============================================================================

ALPHA_SENTENCE = (
    "Total consolidated assets amounted to EUR 48.216,4 million at 31 December "
    "2024, compared with EUR 45.902,1 million at 31 December 2023."
)
BETA_SENTENCE = (
    "Total assets of the Group were 12,940,000 at the period end, down from "
    "13,410,500 at 31 December 2023."
)


def build_results():
    """Extract `total_assets` from both fixtures with a scripted model."""
    schema = support.schema().subset(["total_assets"])
    responses = [
        json.dumps({"fields": {"total_assets": {
            "value": "EUR 48.216,4 million",
            "evidence": ALPHA_SENTENCE,
            "found": True,
        }}}),
        json.dumps({"fields": {"total_assets": {
            "value": "12,940,000",
            "evidence": BETA_SENTENCE,
            "found": True,
        }}}),
    ]
    results = []
    for document, text in zip(support.documents(), responses):
        backend = ScriptedBackend([text])
        results.append(Extractor(schema, backend).extract(document))
    return schema, results


class TestSampling(unittest.TestCase):
    def setUp(self):
        self.schema, self.results = build_results()

    def test_draws_every_available_cell_when_asked_for_more(self):
        cells = draw_sample(self.results, self.schema, per_field=100, seed=1)
        self.assertEqual(len(cells), 2)

    def test_is_reproducible_for_a_fixed_seed(self):
        first = draw_sample(self.results, self.schema, per_field=1, seed=42)
        second = draw_sample(self.results, self.schema, per_field=1, seed=42)
        self.assertEqual([c.cell_id for c in first], [c.cell_id for c in second])

    def test_cell_ids_are_content_derived(self):
        cells = draw_sample(self.results, self.schema, per_field=100, seed=1)
        for cell in cells:
            self.assertEqual(cell.cell_id, cell_id(cell.sha256, cell.field))

    def test_csv_has_the_coder_columns(self):
        cells = draw_sample(self.results, self.schema, per_field=100, seed=1)
        with tempfile.TemporaryDirectory() as tmp:
            path = write_sample_csv(cells, Path(tmp) / "coding.csv")
            with open(path, encoding="utf-8") as handle:
                header = next(csv.reader(handle))
        for column in ("cell_id", "true_value", "true_absent", "coder_note"):
            self.assertIn(column, header)

    def test_empty_sample_raises_rather_than_writing_an_empty_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                write_sample_csv([], Path(tmp) / "coding.csv")


class TestReadLabels(unittest.TestCase):
    def _sheet(self, rows) -> Path:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [p.unlink() for p in tmp.glob("*")] and None)
        path = tmp / "labels.csv"
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(
                handle, fieldnames=["cell_id", "true_value", "true_absent", "coder_note"]
            )
            writer.writeheader()
            writer.writerows(rows)
        return path

    def test_reads_completed_rows(self):
        path = self._sheet([
            {"cell_id": "abc", "true_value": "100", "true_absent": "", "coder_note": ""},
        ])
        labels = read_labels(path)
        self.assertIn("abc", labels)

    def test_skips_uncoded_rows(self):
        path = self._sheet([
            {"cell_id": "abc", "true_value": "100", "true_absent": "", "coder_note": ""},
            {"cell_id": "def", "true_value": "", "true_absent": "", "coder_note": ""},
        ])
        labels = read_labels(path)
        self.assertEqual(set(labels), {"abc"})

    def test_absent_marker_counts_as_coded(self):
        path = self._sheet([
            {"cell_id": "abc", "true_value": "", "true_absent": "yes", "coder_note": ""},
        ])
        self.assertIn("abc", read_labels(path))

    def test_missing_columns_raise_a_readable_error(self):
        tmp = Path(tempfile.mkdtemp())
        path = tmp / "wrong.csv"
        path.write_text("cell_id,value\nabc,1\n", encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            read_labels(path)
        self.assertIn("true_value", str(caught.exception))

    def test_missing_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            read_labels("/nonexistent/labels.csv")


class TestValidation(unittest.TestCase):
    def setUp(self):
        self.schema, self.results = build_results()
        self.cells = draw_sample(self.results, self.schema, per_field=100, seed=1)

    def _labels(self, mapping):
        """Build a labels dict keyed by cell id from {document_name: value}."""
        labels = {}
        for cell in self.cells:
            value = mapping.get(cell.document)
            labels[cell.cell_id] = {
                "cell_id": cell.cell_id,
                "true_value": "" if value is None else str(value),
                "true_absent": "yes" if value is None else "",
                "coder_note": "",
            }
        return labels

    def test_perfect_agreement(self):
        labels = self._labels({
            "alpha_bank.pdf": "EUR 48.216,4 million",
            "beta_holdings.pdf": "12,940,000",
        })
        report = validate(self.results, labels, self.schema, replications=200)
        self.assertEqual(report.n_labelled, 2)
        self.assertAlmostEqual(report.overall_accuracy, 1.0)
        field = report.fields[0]
        self.assertEqual(field.correct, 2)
        self.assertEqual(field.detection_tp, 2)
        self.assertEqual(field.detection_fp, 0)

    def test_disagreement_is_counted_and_listed(self):
        labels = self._labels({
            "alpha_bank.pdf": "EUR 45.902,1 million",  # coder says prior year
            "beta_holdings.pdf": "12,940,000",
        })
        report = validate(self.results, labels, self.schema, replications=200)
        field = report.fields[0]
        self.assertAlmostEqual(field.accuracy, 0.5)
        self.assertEqual(len(field.disagreements), 1)
        self.assertEqual(field.disagreements[0]["document"], "alpha_bank.pdf")

    def test_a_false_positive_is_detected(self):
        labels = self._labels({
            "alpha_bank.pdf": None,  # coder says the document does not state it
            "beta_holdings.pdf": "12,940,000",
        })
        report = validate(self.results, labels, self.schema, replications=200)
        field = report.fields[0]
        self.assertEqual(field.detection_fp, 1)
        self.assertAlmostEqual(field.precision, 0.5)

    def test_kappa_is_not_reported_for_a_continuous_field(self):
        labels = self._labels({
            "alpha_bank.pdf": "EUR 48.216,4 million",
            "beta_holdings.pdf": "12,940,000",
        })
        report = validate(self.results, labels, self.schema, replications=200)
        field = report.fields[0]
        self.assertIsNone(field.label_kappa)
        self.assertIn("not a categorical rating", field.kappa_note)

    def test_report_renders_to_markdown(self):
        labels = self._labels({
            "alpha_bank.pdf": "EUR 48.216,4 million",
            "beta_holdings.pdf": "12,940,000",
        })
        report = validate(self.results, labels, self.schema, replications=200)
        markdown = report.to_markdown()
        self.assertIn("Validation report", markdown)
        self.assertIn("total_assets", markdown)
        self.assertIn("Accuracy", markdown)

    def test_report_serialises_to_json(self):
        labels = self._labels({"alpha_bank.pdf": "EUR 48.216,4 million",
                               "beta_holdings.pdf": "12,940,000"})
        report = validate(self.results, labels, self.schema, replications=200)
        payload = json.loads(report.to_json())
        self.assertEqual(payload["n_labelled"], 2)
        self.assertIn("fields", payload)

    def test_labels_for_unknown_cells_are_ignored(self):
        labels = {"deadbeef": {"cell_id": "deadbeef", "true_value": "1",
                               "true_absent": "", "coder_note": ""}}
        report = validate(self.results, labels, self.schema, replications=100)
        self.assertEqual(report.n_labelled, 0)


class TestAgreementSemantics(unittest.TestCase):
    """Design decisions the numbers depend on, pinned down."""

    def setUp(self):
        self.schema, self.results = build_results()
        self.cells = draw_sample(self.results, self.schema, per_field=100, seed=1)

    def test_correctly_reported_absence_counts_as_agreement(self):
        # Both the model and the coder say the field is not stated. A metric
        # that ignored this would reward an extractor that always guesses.
        schema = support.schema().subset(["total_assets"])
        backend = ScriptedBackend([json.dumps({"fields": {"total_assets": {
            "value": None, "evidence": "", "found": False}}})])
        results = [Extractor(schema, backend).extract(support.document("alpha_bank"))]
        cells = draw_sample(results, schema, per_field=10, seed=1)
        labels = {
            c.cell_id: {"cell_id": c.cell_id, "true_value": "",
                        "true_absent": "yes", "coder_note": ""}
            for c in cells
        }
        report = validate(results, labels, schema, replications=100)
        self.assertAlmostEqual(report.overall_accuracy, 1.0)
        self.assertEqual(report.fields[0].detection_tn, 1)

    def _label_with(self, alpha_value: str, beta_value: str):
        labels = {}
        for cell in self.cells:
            true = alpha_value if cell.document.startswith("alpha") else beta_value
            labels[cell.cell_id] = {"cell_id": cell.cell_id, "true_value": true,
                                    "true_absent": "", "coder_note": ""}
        return labels

    def test_coder_labels_are_parsed_with_the_same_rules_as_the_model(self):
        # The coder copies the figure as written, exactly as the model was
        # asked to. Symmetry is what makes the comparison fair.
        labels = self._label_with("EUR 48.216,4 million", "12,940,000")
        report = validate(self.results, labels, self.schema, replications=100)
        self.assertAlmostEqual(report.overall_accuracy, 1.0)

    def test_a_transposition_is_not_absorbed_by_the_tolerance(self):
        labels = self._label_with("EUR 48.126,4 million", "12,940,000")
        report = validate(self.results, labels, self.schema, replications=100)
        self.assertAlmostEqual(report.overall_accuracy, 0.5)

    def test_a_pre_converted_label_is_read_under_the_schema_convention(self):
        """Documents the trap the sampling sheet warns coders about.

        The schema declares `unit: millions` with `source_scale: thousands`, so
        a bare "48216.4" in the label column means 48,216.4 thousand -- that is,
        48.2 million -- and correctly fails to match 48,216.4 million. Coders
        copy what the document says; they do not convert.
        """
        labels = self._label_with("48216.4", "12,940,000")
        report = validate(self.results, labels, self.schema, replications=100)
        self.assertAlmostEqual(report.overall_accuracy, 0.5)


class TestCoderErrorHandling(unittest.TestCase):
    """A coding sheet is ground truth. Errors in it must not be absorbed."""

    def _boolean_setup(self):
        schema = support.schema().subset(["going_concern_flag"])
        backend = ScriptedBackend([json.dumps({"fields": {"going_concern_flag": {
            "value": "true",
            "evidence": "The Directors draw attention to a material uncertainty "
                        "related to going concern.",
            "found": True,
        }}})])
        results = [Extractor(schema, backend).extract(support.document("beta_holdings"))]
        cells = draw_sample(results, schema, per_field=10, seed=1)
        return schema, results, cells

    def test_an_unparseable_label_is_excluded_and_counted(self):
        # A coder told to copy what the document says will write prose into a
        # boolean field. Falling back to the raw string would make
        # bool("material uncertainty disclosed") == True, silently scoring the
        # coding error as agreement with a model that said True.
        schema, results, cells = self._boolean_setup()
        labels = {
            c.cell_id: {"cell_id": c.cell_id,
                        "true_value": "material uncertainty disclosed",
                        "true_absent": "", "coder_note": ""}
            for c in cells
        }
        report = validate(results, labels, schema, replications=100)
        self.assertEqual(report.n_labelled, 0)
        self.assertEqual(report.fields[0].unparseable_labels, len(cells))

    def test_a_readable_boolean_label_is_scored(self):
        schema, results, cells = self._boolean_setup()
        labels = {
            c.cell_id: {"cell_id": c.cell_id, "true_value": "yes",
                        "true_absent": "", "coder_note": ""}
            for c in cells
        }
        report = validate(results, labels, schema, replications=100)
        self.assertEqual(report.n_labelled, len(cells))
        self.assertEqual(report.fields[0].unparseable_labels, 0)
        self.assertAlmostEqual(report.overall_accuracy, 1.0)

    def test_a_row_claiming_both_absence_and_a_value_is_excluded(self):
        schema, results, cells = self._boolean_setup()
        labels = {
            c.cell_id: {"cell_id": c.cell_id, "true_value": "yes",
                        "true_absent": "yes", "coder_note": ""}
            for c in cells
        }
        report = validate(results, labels, schema, replications=100)
        self.assertEqual(report.fields[0].unparseable_labels, len(cells))


class TestNumericDiagnostics(unittest.TestCase):

    def test_within_tolerance_is_not_just_accuracy(self):
        """The bug this pins down: it used to be `correct / n` verbatim.

        Both statistics are built here from the same run, and they must differ.
        One document is correctly reported as not stating the field -- an
        agreement, so it belongs in accuracy -- while the other is extracted
        with the wrong figure. Accuracy is therefore 1/2 and the share of
        numeric comparisons within tolerance is 0/1.
        """
        schema = support.schema().subset(["total_assets"])
        found = json.dumps({"fields": {"total_assets": {
            "value": "EUR 48.216,4 million",
            "evidence": ALPHA_SENTENCE,
            "found": True,
        }}})
        absent = json.dumps({"fields": {"total_assets": {
            "value": None, "evidence": "", "found": False,
        }}})

        results = []
        for document, response in zip(support.documents(), [found, absent]):
            results.append(Extractor(schema, ScriptedBackend([response])).extract(document))

        cells = draw_sample(results, schema, per_field=10, seed=1)
        labels = {}
        for cell in cells:
            if cell.document.startswith("alpha"):
                # The coder reads the prior-year column: a real disagreement.
                labels[cell.cell_id] = {"cell_id": cell.cell_id,
                                        "true_value": "EUR 45.902,1 million",
                                        "true_absent": "", "coder_note": ""}
            else:
                labels[cell.cell_id] = {"cell_id": cell.cell_id, "true_value": "",
                                        "true_absent": "yes", "coder_note": ""}

        report = validate(results, labels, schema, replications=100)
        field = report.fields[0]
        self.assertEqual(field.n, 2)
        self.assertAlmostEqual(field.accuracy, 0.5)
        self.assertEqual(field.numeric_pairs, 1, "only one cell has two numbers")
        self.assertEqual(field.within_tolerance, 0.0)
        self.assertNotEqual(field.within_tolerance, field.accuracy)

    def test_bootstrap_draws_are_recorded(self):
        schema, results = build_results()
        cells = draw_sample(results, schema, per_field=10, seed=1)
        labels = {
            c.cell_id: {"cell_id": c.cell_id, "true_value": "EUR 48.216,4 million"
                        if c.document.startswith("alpha") else "12,940,000",
                        "true_absent": "", "coder_note": ""}
            for c in cells
        }
        report = validate(results, labels, schema, replications=300)
        self.assertGreater(report.fields[0].bootstrap_draws, 0)


if __name__ == "__main__":
    unittest.main()
