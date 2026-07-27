"""The command-line interface, exercised end to end.

Everything runs against the offline ``rule`` provider, so the whole workflow --
init, doctor, extract, explain, sample, validate, compare -- is covered without
a key or a network call. That matters beyond convenience: it means CI proves the
documented commands work, and the README cannot drift away from the code.
"""

from __future__ import annotations

import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from . import support
from index.cli import main


def run(*args) -> tuple:
    """Invoke the CLI, returning ``(exit_code, stdout, stderr)``.

    ``--help`` and ``--version`` make argparse call ``sys.exit`` rather than
    return, so that is caught and turned into an ordinary exit code.
    """
    out, err = io.StringIO(), io.StringIO()
    try:
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
    except SystemExit as exit_:
        code = int(exit_.code or 0)
    return code, out.getvalue(), err.getvalue()


class CLITestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

        from . import fixtures

        self.schema_path = self.tmp / "schema.yaml"
        self.schema_path.write_text(fixtures.FIXTURE_SCHEMA, encoding="utf-8")
        self.pdfs = [str(p) for p in support.pdf_paths().values()]

    def extract_into(self, out: str = "run", *extra) -> Path:
        directory = self.tmp / out
        code, _, err = run(
            "extract", str(self.schema_path), *self.pdfs,
            "--provider", "rule", "--out", str(directory), *extra,
        )
        self.assertEqual(code, 0, err)
        return directory


class TestTopLevel(unittest.TestCase):
    def test_no_arguments_prints_help(self):
        code, out, _ = run()
        self.assertEqual(code, 0)
        self.assertIn("usage", out.lower())

    def test_help_lists_every_command(self):
        code, out, _ = run("--help")
        self.assertEqual(code, 0)
        for command in ("init", "doctor", "extract", "explain", "sample",
                        "validate", "compare", "models"):
            self.assertIn(command, out)

    def test_version(self):
        from index import __version__

        code, out, _ = run("--version")
        self.assertEqual(code, 0)
        self.assertIn(__version__, out)


class TestInit(CLITestCase):
    def test_writes_a_valid_schema(self):
        path = self.tmp / "new.yaml"
        code, out, _ = run("init", str(path))
        self.assertEqual(code, 0)
        self.assertTrue(path.is_file())
        self.assertIn(str(path), out)

        from index.schema import load_schema

        self.assertTrue(load_schema(path).fields)

    def test_refuses_to_overwrite(self):
        path = self.tmp / "new.yaml"
        run("init", str(path))
        code, _, err = run("init", str(path))
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)

    def test_force_overwrites(self):
        path = self.tmp / "new.yaml"
        run("init", str(path))
        code, _, _ = run("init", str(path), "--force")
        self.assertEqual(code, 0)


class TestDoctor(CLITestCase):
    def test_reports_dependencies(self):
        code, out, _ = run("doctor")
        self.assertIn("pdfplumber", out)
        self.assertIn("dependencies", out)
        self.assertIn(code, (0, 1))

    def test_validates_a_schema(self):
        code, out, _ = run("doctor", "--schema", str(self.schema_path))
        self.assertIn("test_bank_disclosures", out)

    def test_reports_an_invalid_schema(self):
        bad = self.tmp / "bad.yaml"
        bad.write_text("name: x\nfields: [{name: '2bad'}]\n", encoding="utf-8")
        code, out, _ = run("doctor", "--schema", str(bad))
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out)


class TestExtract(CLITestCase):
    def test_writes_every_output_file(self):
        directory = self.extract_into()
        for name in ("data.csv", "provenance.csv", "results.json", "manifest.json"):
            self.assertTrue((directory / name).is_file(), f"{name} was not written")

    def test_data_csv_has_one_row_per_document(self):
        directory = self.extract_into()
        with open(directory / "data.csv", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 2)
        self.assertIn("total_assets", rows[0])
        self.assertIn("total_assets__page", rows[0])
        self.assertIn("total_assets__status", rows[0])

    def test_provenance_csv_has_one_row_per_cell(self):
        directory = self.extract_into()
        with open(directory / "provenance.csv", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 2 * len(support.schema().fields))
        self.assertIn("evidence", rows[0])
        self.assertIn("char_start", rows[0])

    def test_manifest_is_valid(self):
        directory = self.extract_into()
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["totals"]["documents"], 2)
        self.assertEqual(len(manifest["inputs"]), 2)

    def test_results_json_round_trips(self):
        from index.extract import load_results

        directory = self.extract_into()
        results = load_results(directory / "results.json")
        self.assertEqual(len(results), 2)
        self.assertTrue(all(r.fields for r in results))

    def test_dry_run_writes_nothing(self):
        directory = self.tmp / "dry"
        code, out, _ = run(
            "extract", str(self.schema_path), *self.pdfs,
            "--provider", "rule", "--out", str(directory), "--dry-run",
        )
        self.assertEqual(code, 0)
        self.assertIn("dry run", out)
        self.assertFalse(directory.exists())

    def test_xlsx_export(self):
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest("openpyxl not installed")
        directory = self.extract_into("xlsxrun", "--xlsx")
        self.assertTrue((directory / "data.xlsx").is_file())

    def test_missing_schema_fails_cleanly(self):
        code, _, err = run(
            "extract", str(self.tmp / "nope.yaml"), *self.pdfs, "--provider", "rule"
        )
        self.assertEqual(code, 1)
        self.assertIn("no such schema", err)

    def test_missing_document_fails_cleanly(self):
        code, _, err = run(
            "extract", str(self.schema_path), str(self.tmp / "nope.pdf"),
            "--provider", "rule", "--out", str(self.tmp / "x"),
        )
        self.assertEqual(code, 1)
        self.assertIn("no such file", err)

    def test_unknown_provider_fails_cleanly(self):
        code, _, err = run(
            "extract", str(self.schema_path), *self.pdfs,
            "--provider", "telepathy", "--out", str(self.tmp / "x"),
        )
        self.assertEqual(code, 1)
        self.assertIn("unknown provider", err)

    def test_notes_reach_the_manifest(self):
        directory = self.extract_into("noted", "--notes", "first pass, July")
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["notes"], "first pass, July")


class TestExplain(CLITestCase):
    def test_shows_the_ranking(self):
        code, out, err = run("explain", str(self.schema_path), self.pdfs[0])
        self.assertEqual(code, 0, err)
        self.assertIn("segments by BM25", out)
        self.assertIn("query terms", out)

    def test_restricting_to_one_field(self):
        code, out, _ = run(
            "explain", str(self.schema_path), self.pdfs[0], "--field", "auditor"
        )
        self.assertEqual(code, 0)
        self.assertIn("kpmg", out.lower())

    def test_grounding_a_quote(self):
        code, out, _ = run(
            "explain", str(self.schema_path), self.pdfs[0],
            "--quote", "Total consolidated assets amounted to EUR 48.216,4 million",
        )
        self.assertEqual(code, 0)
        self.assertIn("grounded  True", out)

    def test_grounding_an_invented_quote(self):
        code, out, _ = run(
            "explain", str(self.schema_path), self.pdfs[0],
            "--quote", "The bank operates a fleet of submarines in the Baltic",
        )
        self.assertEqual(code, 0)
        self.assertIn("grounded  False", out)


class TestSampleAndValidate(CLITestCase):
    def test_full_workflow(self):
        directory = self.extract_into()
        coding = self.tmp / "coding.csv"

        code, out, err = run(
            "sample", str(directory / "results.json"), str(self.schema_path),
            "-n", "5", "--out", str(coding),
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(coding.is_file())
        self.assertIn("true_value", out)

        # Fill the sheet in as a coder would: copy the model's raw value.
        with open(coding, encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
            header = list(rows[0].keys())
        for row in rows:
            row["true_value"] = row["model_raw_value"]
            row["true_absent"] = "yes" if not row["model_raw_value"] else ""
        with open(coding, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows)

        report = self.tmp / "validation"
        code, out, err = run(
            "validate", str(directory / "results.json"), str(self.schema_path),
            str(coding), "--out", str(report), "--replications", "100",
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(report.with_suffix(".md").is_file())
        self.assertTrue(report.with_suffix(".json").is_file())
        self.assertIn("Validation report", out)

        payload = json.loads(report.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertGreater(payload["n_labelled"], 0)
        self.assertTrue(payload["run_id"], "the run id should be picked up from the manifest")

    def test_sample_is_reproducible(self):
        directory = self.extract_into()
        first, second = self.tmp / "a.csv", self.tmp / "b.csv"
        for path in (first, second):
            run("sample", str(directory / "results.json"), str(self.schema_path),
                "-n", "3", "--seed", "99", "--out", str(path))
        self.assertEqual(
            first.read_text(encoding="utf-8"), second.read_text(encoding="utf-8")
        )

    def test_sample_can_be_restricted_to_fields(self):
        directory = self.extract_into()
        path = self.tmp / "subset.csv"
        run("sample", str(directory / "results.json"), str(self.schema_path),
            "--fields", "total_assets", "--out", str(path))
        with open(path, encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertTrue(rows)
        self.assertEqual({r["field"] for r in rows}, {"total_assets"})

    def test_validate_rejects_an_uncoded_sheet(self):
        directory = self.extract_into()
        coding = self.tmp / "blank.csv"
        run("sample", str(directory / "results.json"), str(self.schema_path),
            "--out", str(coding))
        code, _, err = run(
            "validate", str(directory / "results.json"), str(self.schema_path),
            str(coding), "--out", str(self.tmp / "v"),
        )
        self.assertEqual(code, 1)
        self.assertIn("no completed rows", err)


class TestFailureModes(CLITestCase):
    """Every one of these used to end in a traceback or a silent success."""

    def test_unknown_field_in_explain(self):
        code, _, err = run("explain", str(self.schema_path), self.pdfs[0],
                           "--field", "definitely_not_a_field")
        self.assertEqual(code, 1)
        self.assertIn("no field", err)
        self.assertIn("total_assets", err, "the error should list what is available")

    def test_a_corrupt_pdf_is_skipped_not_fatal(self):
        junk = self.tmp / "junk.pdf"
        junk.write_text("this is not a PDF", encoding="utf-8")
        directory = self.tmp / "mixed"
        code, _, err = run(
            "extract", str(self.schema_path), str(junk), *self.pdfs,
            "--provider", "rule", "--out", str(directory),
        )
        self.assertEqual(code, 0, err)
        self.assertIn("skipped junk.pdf", err)
        self.assertTrue((directory / "data.csv").is_file())

    def test_a_run_where_nothing_parses_fails(self):
        junk = self.tmp / "only-junk.pdf"
        junk.write_text("this is not a PDF", encoding="utf-8")
        code, _, err = run("extract", str(self.schema_path), str(junk),
                           "--provider", "rule", "--out", str(self.tmp / "none"))
        self.assertEqual(code, 1)
        self.assertIn("no documents could be parsed", err)

    def test_a_malformed_results_file_is_rejected(self):
        bad = self.tmp / "bad.json"
        bad.write_text('{"results": "nonsense"}', encoding="utf-8")
        code, _, err = run("sample", str(bad), str(self.schema_path),
                           "--out", str(self.tmp / "x.csv"))
        self.assertEqual(code, 1)
        self.assertIn("does not look like a results file", err)

    def test_a_sheet_from_a_different_run_is_rejected(self):
        # The cell_id column exists to catch exactly this. Scoring it as a
        # clean n=0 report would be worse than failing.
        directory = self.extract_into()
        coding = self.tmp / "coding.csv"
        run("sample", str(directory / "results.json"), str(self.schema_path),
            "-n", "3", "--out", str(coding))

        with open(coding, encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
            header = list(rows[0].keys())
        for row in rows:
            row["cell_id"] = "deadbeef" + row["cell_id"][8:]
            row["true_value"] = row["model_raw_value"] or ""
            row["true_absent"] = "" if row["model_raw_value"] else "yes"
        with open(coding, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows)

        code, _, err = run("validate", str(directory / "results.json"),
                           str(self.schema_path), str(coding),
                           "--out", str(self.tmp / "v"))
        self.assertEqual(code, 1)
        self.assertIn("match a cell", err)

    def test_the_sampling_sheet_shows_the_source_passage(self):
        directory = self.extract_into()
        coding = self.tmp / "coding.csv"
        run("sample", str(directory / "results.json"), str(self.schema_path),
            "--out", str(coding))
        with open(coding, encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        grounded = [r for r in rows if r["page"]]
        self.assertTrue(grounded, "the fixture run should ground something")
        self.assertTrue(all(r["source_snippet"] for r in grounded),
                        "a coder needs the passage, not an empty column")


class TestCompare(CLITestCase):
    def test_identical_runs(self):
        first = self.extract_into("one")
        second = self.extract_into("two")
        code, out, err = run(
            "compare", str(first / "manifest.json"), str(second / "manifest.json")
        )
        self.assertEqual(code, 0, err)
        self.assertIn("no differences found", out)

    def test_different_settings(self):
        first = self.extract_into("one")
        second = self.extract_into("two", "--min-grounding-ratio", "0.5")
        code, out, _ = run(
            "compare", str(first / "manifest.json"), str(second / "manifest.json")
        )
        self.assertEqual(code, 0)
        self.assertIn("min_grounding_ratio", out)

    def test_missing_manifest_fails_cleanly(self):
        code, _, err = run("compare", str(self.tmp / "a.json"), str(self.tmp / "b.json"))
        self.assertEqual(code, 1)
        self.assertTrue(err)


if __name__ == "__main__":
    unittest.main()
