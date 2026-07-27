"""Schema validation and identity.

Two properties matter. Schemas must reject bad input loudly and early -- before
a document is parsed or a token is spent -- and a schema's hash must depend on
its meaning rather than on its formatting, because that hash is what a manifest
uses to claim two runs measured the same thing.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import yaml

from . import support
from index.schema import ExtractionSchema, FieldSpec, load_schema

MINIMAL = {
    "name": "minimal",
    "fields": [{"name": "entity", "type": "string"}],
}


class TestFieldSpec(unittest.TestCase):
    def test_defaults(self):
        spec = FieldSpec(name="x")
        self.assertEqual(spec.type, "string")
        self.assertFalse(spec.required)
        self.assertEqual(spec.unit, "units")

    def test_name_must_be_an_identifier(self):
        for bad in ["2fields", "has space", "has-dash", ""]:
            with self.subTest(name=bad):
                with self.assertRaises(Exception):
                    FieldSpec(name=bad)

    def test_enum_requires_choices(self):
        with self.assertRaises(Exception):
            FieldSpec(name="auditor", type="enum")

    def test_choices_require_enum(self):
        with self.assertRaises(Exception):
            FieldSpec(name="auditor", type="string", choices=["a", "b"])

    def test_unknown_unit_rejected(self):
        with self.assertRaises(Exception):
            FieldSpec(name="assets", type="currency", unit="stones")

    def test_unknown_source_scale_rejected(self):
        with self.assertRaises(Exception):
            FieldSpec(name="assets", type="currency", source_scale="stones")

    def test_unknown_type_rejected(self):
        with self.assertRaises(Exception):
            FieldSpec(name="x", type="colour")

    def test_extra_keys_rejected(self):
        # A typo in a schema key must fail rather than being ignored, or a
        # researcher will believe a setting is in force when it is not.
        with self.assertRaises(Exception):
            FieldSpec(name="x", tpye="string")

    def test_type_hint_mentions_enum_choices(self):
        spec = FieldSpec(name="auditor", type="enum", choices=["KPMG", "PwC"])
        self.assertIn("KPMG", spec.type_hint)

    def test_type_hint_mentions_the_unit(self):
        spec = FieldSpec(name="assets", type="currency", unit="millions")
        self.assertIn("millions", spec.type_hint)


class TestExtractionSchema(unittest.TestCase):
    def test_requires_at_least_one_field(self):
        with self.assertRaises(Exception):
            ExtractionSchema(name="empty", fields=[])

    def test_rejects_duplicate_field_names(self):
        with self.assertRaises(Exception):
            ExtractionSchema(
                name="dupes",
                fields=[{"name": "x"}, {"name": "x"}],
            )

    def test_field_lookup(self):
        schema = support.schema()
        self.assertEqual(schema.field("total_assets").type, "currency")
        with self.assertRaises(KeyError):
            schema.field("nonexistent")

    def test_subset_keeps_only_named_fields(self):
        schema = support.schema()
        subset = schema.subset(["total_assets", "auditor"])
        self.assertEqual(subset.field_names, ["total_assets", "auditor"])

    def test_yaml_round_trip(self):
        schema = support.schema()
        restored = ExtractionSchema.model_validate(yaml.safe_load(schema.to_yaml()))
        self.assertEqual(restored.hash, schema.hash)


class TestSchemaHash(unittest.TestCase):
    def test_hash_is_stable_across_instances(self):
        a = ExtractionSchema.model_validate(MINIMAL)
        b = ExtractionSchema.model_validate(MINIMAL)
        self.assertEqual(a.hash, b.hash)

    def test_hash_ignores_key_order(self):
        reordered = {
            "fields": [{"type": "string", "name": "entity"}],
            "name": "minimal",
        }
        self.assertEqual(
            ExtractionSchema.model_validate(MINIMAL).hash,
            ExtractionSchema.model_validate(reordered).hash,
        )

    def test_hash_changes_when_meaning_changes(self):
        base = ExtractionSchema.model_validate(MINIMAL)
        for change in (
            {"name": "renamed"},
            {"version": 2},
            {"instructions": "different context"},
        ):
            with self.subTest(change=change):
                other = ExtractionSchema.model_validate({**MINIMAL, **change})
                self.assertNotEqual(base.hash, other.hash)

    def test_hash_changes_when_a_field_description_changes(self):
        base = ExtractionSchema.model_validate(MINIMAL)
        changed = ExtractionSchema.model_validate(
            {
                "name": "minimal",
                "fields": [
                    {"name": "entity", "type": "string", "description": "the issuer"}
                ],
            }
        )
        self.assertNotEqual(base.hash, changed.hash)

    def test_short_hash_is_a_prefix(self):
        schema = ExtractionSchema.model_validate(MINIMAL)
        self.assertTrue(schema.hash.startswith(schema.short_hash))

    def test_canonical_form_is_valid_json(self):
        json.loads(ExtractionSchema.model_validate(MINIMAL).canonical())


class TestLoadSchema(unittest.TestCase):
    def _write(self, content: str, suffix: str = ".yaml") -> Path:
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=suffix, delete=False, encoding="utf-8"
        )
        handle.write(content)
        handle.close()
        self.addCleanup(lambda: Path(handle.name).unlink(missing_ok=True))
        return Path(handle.name)

    def test_loads_yaml(self):
        path = self._write(yaml.safe_dump(MINIMAL))
        self.assertEqual(load_schema(path).name, "minimal")

    def test_loads_json(self):
        path = self._write(json.dumps(MINIMAL), suffix=".json")
        self.assertEqual(load_schema(path).name, "minimal")

    def test_loads_the_fixture_schema(self):
        from . import fixtures

        path = self._write(fixtures.FIXTURE_SCHEMA)
        schema = load_schema(path)
        self.assertEqual(len(schema.fields), 6)

    def test_missing_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            load_schema("/nonexistent/schema.yaml")

    def test_malformed_yaml_raises_a_readable_error(self):
        path = self._write("name: [unclosed\n")
        with self.assertRaises(ValueError) as caught:
            load_schema(path)
        self.assertIn(path.name, str(caught.exception))

    def test_non_mapping_top_level_raises(self):
        path = self._write("- just\n- a\n- list\n")
        with self.assertRaises(ValueError):
            load_schema(path)

    def test_invalid_schema_names_the_file(self):
        path = self._write(yaml.safe_dump({"name": "x", "fields": [{"name": "2bad"}]}))
        with self.assertRaises(ValueError) as caught:
            load_schema(path)
        self.assertIn(path.name, str(caught.exception))


class TestStarterSchema(unittest.TestCase):
    def test_the_starter_schema_shipped_with_the_cli_is_valid(self):
        """`index init` must not emit something `index extract` then rejects."""
        from index.cli import STARTER_SCHEMA

        schema = ExtractionSchema.model_validate(yaml.safe_load(STARTER_SCHEMA))
        self.assertTrue(schema.fields)


if __name__ == "__main__":
    unittest.main()
