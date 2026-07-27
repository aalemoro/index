"""The run manifest.

A manifest exists to answer, months later: which files, which variable
definition, which model, and how much of the output was accepted. These tests
check that it records those faithfully, and that ``compare`` can find the one
line that explains why two runs differ.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from . import support
from index.backends import RuleBackend
from index.extract import ExtractionSettings, Extractor
from index.manifest import RunManifest, compare, load_manifest, write_manifest


def build(schema=None, settings=None, documents=None) -> RunManifest:
    schema = schema or support.schema()
    settings = settings or ExtractionSettings()
    backend = RuleBackend()
    results = Extractor(schema, backend, settings=settings).extract_many(
        documents if documents is not None else support.documents()
    )
    return RunManifest.build(
        schema=schema, backend_info=backend.info, settings=settings, results=results
    )


class TestContents(unittest.TestCase):
    def setUp(self):
        self.manifest = build()

    def test_records_the_schema_identity(self):
        schema = support.schema()
        self.assertEqual(self.manifest.schema_name, schema.name)
        self.assertEqual(self.manifest.schema_hash, schema.hash)
        self.assertEqual(self.manifest.schema_version, schema.version)

    def test_embeds_the_canonical_schema(self):
        # The hash alone proves two runs differ; the canonical form says how.
        payload = json.loads(self.manifest.schema_canonical)
        self.assertIn("fields", payload)

    def test_records_the_backend(self):
        self.assertEqual(self.manifest.backend["provider"], "offline-rule")
        self.assertEqual(self.manifest.backend["temperature"], 0.0)

    def test_records_the_settings(self):
        self.assertIn("min_grounding_ratio", self.manifest.settings)
        self.assertIn("max_excerpt_chars", self.manifest.settings)

    def test_identifies_inputs_by_content_hash(self):
        self.assertEqual(len(self.manifest.inputs), 2)
        for record in self.manifest.inputs:
            self.assertEqual(len(record["sha256"]), 64)
            self.assertGreater(record["bytes"], 0)
            self.assertGreaterEqual(record["pages"], 1)

    def test_totals_are_consistent(self):
        totals = self.manifest.totals
        self.assertEqual(totals["documents"], 2)
        self.assertEqual(totals["cells"], 2 * len(support.schema().fields))
        self.assertLessEqual(totals["accepted"], totals["cells"])
        self.assertAlmostEqual(
            totals["acceptance_rate"], totals["accepted"] / totals["cells"], places=4
        )

    def test_status_counts_sum_to_the_cell_count(self):
        self.assertEqual(
            sum(self.manifest.status_counts.values()), self.manifest.totals["cells"]
        )

    def test_per_field_breakdown_covers_every_field(self):
        self.assertEqual(
            set(self.manifest.per_field), set(support.schema().field_names)
        )

    def test_records_the_prompt_version(self):
        self.assertTrue(self.manifest.prompt_version)
        self.assertEqual(len(self.manifest.prompt_version), 12)

    def test_username_is_not_recorded_by_default(self):
        # Manifests are meant to be committed to public repositories.
        self.assertNotIn("user", self.manifest.environment)
        self.assertNotIn("host", self.manifest.environment)

    def test_username_can_be_opted_into(self):
        schema = support.schema()
        backend = RuleBackend()
        settings = ExtractionSettings()
        results = Extractor(schema, backend).extract_many(support.documents()[:1])
        manifest = RunManifest.build(
            schema=schema,
            backend_info=backend.info,
            settings=settings,
            results=results,
            include_user=True,
        )
        self.assertIn("user", manifest.environment)

    def test_summary_is_human_readable(self):
        summary = self.manifest.summary()
        self.assertIn(self.manifest.run_id, summary)
        self.assertIn("documents", summary)


class TestSerialisation(unittest.TestCase):
    def test_round_trip(self):
        manifest = build()
        with tempfile.TemporaryDirectory() as tmp:
            path = write_manifest(manifest, Path(tmp) / "manifest.json")
            restored = load_manifest(path)
        self.assertEqual(restored.run_id, manifest.run_id)
        self.assertEqual(restored.schema_hash, manifest.schema_hash)
        self.assertEqual(restored.totals, manifest.totals)

    def test_is_valid_json(self):
        json.loads(build().to_json())

    def test_creates_parent_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_manifest(build(), Path(tmp) / "a" / "b" / "manifest.json")
            self.assertTrue(path.is_file())


class TestCompare(unittest.TestCase):
    def test_identical_runs_report_no_differences(self):
        first, second = build(), build()
        self.assertEqual(compare(first, second), ["no differences found"])

    def test_schema_change_is_reported(self):
        first = build()
        second = build(schema=support.schema().subset(["total_assets"]))
        self.assertTrue(any("schema differs" in line for line in compare(first, second)))

    def test_settings_change_is_reported(self):
        first = build()
        second = build(settings=ExtractionSettings(min_grounding_ratio=0.5))
        differences = compare(first, second)
        self.assertTrue(any("min_grounding_ratio" in line for line in differences))

    def test_input_change_is_reported(self):
        first = build()
        second = build(documents=support.documents()[:1])
        self.assertTrue(any("inputs differ" in line for line in compare(first, second)))

    def test_model_change_is_reported(self):
        first = build()
        second = build()
        second.backend = {**second.backend, "model": "some/other-model"}
        self.assertTrue(any("model differs" in line for line in compare(first, second)))

    def test_prompt_change_is_reported(self):
        first = build()
        second = build()
        second.prompt_version = "0000deadbeef"
        differences = compare(first, second)
        self.assertTrue(any("prompt differs" in line for line in differences))

    def test_identical_config_with_different_output_is_named_as_such(self):
        """The line researchers actually need: it was the model, not you."""
        first = build()
        second = build()
        second.totals = {**second.totals, "acceptance_rate": first.totals["acceptance_rate"] + 0.1}
        differences = compare(first, second)
        self.assertTrue(any("non-determinism" in line for line in differences))


if __name__ == "__main__":
    unittest.main()
