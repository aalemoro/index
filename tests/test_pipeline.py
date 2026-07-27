"""The extraction pipeline, end to end.

Everything here runs offline. A :class:`ScriptedBackend` stands in for a model,
which lets the tests assert on cases a live model produces only occasionally --
an invented quote, a transposed digit, a truncated response -- and assert on
them deterministically.

The most important tests in the file are the adversarial ones. It is easy to
build an extractor that works when the model behaves; the reason to build this
one is what happens when it does not.
"""

from __future__ import annotations

import json
import unittest

from . import support
from index.backends import RuleBackend, ScriptedBackend
from index.backends.base import BackendError
from index.extract import DocumentResult, ExtractionSettings, Extractor, Status


def response(**fields) -> str:
    """Build a model response with one entry per named field."""
    return json.dumps({"fields": fields})


def cell(value, evidence, found=True) -> dict:
    return {"value": value, "evidence": evidence, "found": found}


ALPHA_ASSETS_SENTENCE = (
    "Total consolidated assets amounted to EUR 48.216,4 million at 31 December "
    "2024, compared with EUR 45.902,1 million at 31 December 2023."
)


class TestHappyPath(unittest.TestCase):
    def setUp(self):
        self.schema = support.schema().subset(["total_assets"])
        self.doc = support.document("alpha_bank")

    def test_a_well_behaved_answer_is_accepted(self):
        backend = ScriptedBackend([
            response(total_assets=cell("EUR 48.216,4 million", ALPHA_ASSETS_SENTENCE))
        ])
        result = Extractor(self.schema, backend).extract(self.doc)
        field = result.fields["total_assets"]

        self.assertIs(field.status, Status.EXTRACTED)
        self.assertAlmostEqual(field.value, 48216.4)
        self.assertTrue(field.accepted)

    def test_an_accepted_value_carries_a_citation(self):
        backend = ScriptedBackend([
            response(total_assets=cell("EUR 48.216,4 million", ALPHA_ASSETS_SENTENCE))
        ])
        result = Extractor(self.schema, backend).extract(self.doc)
        field = result.fields["total_assets"]

        self.assertIsNotNone(field.page)
        self.assertIsNotNone(field.span)
        start, end = field.span
        self.assertEqual(self.doc.text[start:end], field.grounding.span.text)
        self.assertIn("48.216,4", field.grounding.span.text)

    def test_result_records_provenance_metadata(self):
        backend = ScriptedBackend([
            response(total_assets=cell("EUR 48.216,4 million", ALPHA_ASSETS_SENTENCE))
        ])
        result = Extractor(self.schema, backend).extract(self.doc)

        self.assertEqual(result.sha256, self.doc.sha256)
        self.assertEqual(result.document_name, self.doc.path.name)
        self.assertEqual(result.calls, 1)
        self.assertTrue(result.started_at)
        self.assertGreater(result.excerpt_chars, 0)

    def test_absence_is_a_legitimate_answer(self):
        backend = ScriptedBackend([
            response(total_assets=cell(None, "", found=False))
        ])
        result = Extractor(self.schema, backend).extract(self.doc)
        field = result.fields["total_assets"]

        self.assertIs(field.status, Status.ABSENT)
        self.assertIsNone(field.value)
        self.assertFalse(field.status.needs_review)


class TestAdversarial(unittest.TestCase):
    """What happens when the model misbehaves."""

    def setUp(self):
        self.schema = support.schema().subset(["total_assets"])
        self.doc = support.document("alpha_bank")

    def _run(self, backend) -> DocumentResult:
        return Extractor(self.schema, backend).extract(self.doc)

    def test_invented_evidence_is_rejected(self):
        result = self._run(ScriptedBackend([
            response(total_assets=cell(
                "EUR 99.999,9 million",
                "Total consolidated assets amounted to EUR 99.999,9 million, a "
                "record for the Group's forty year history.",
            ))
        ]))
        field = result.fields["total_assets"]

        self.assertIs(field.status, Status.UNGROUNDED)
        self.assertIsNone(field.value)
        self.assertTrue(field.status.needs_review)

    def test_a_value_absent_from_a_real_quote_is_rejected(self):
        """Right sentence, wrong number: the failure grounding alone misses."""
        result = self._run(ScriptedBackend([
            response(total_assets=cell("EUR 48.126,4 million", ALPHA_ASSETS_SENTENCE))
        ]))
        field = result.fields["total_assets"]

        self.assertIs(field.status, Status.UNSUPPORTED)
        self.assertIsNone(field.value)
        self.assertIn("48216", field.reason.replace(",", "").replace(".", ""))

    def test_an_unparseable_value_is_rejected(self):
        result = self._run(ScriptedBackend([
            response(total_assets=cell("quite a lot of money", ALPHA_ASSETS_SENTENCE))
        ]))
        self.assertIs(result.fields["total_assets"].status, Status.INVALID)

    def test_a_missing_field_is_reported_as_missing(self):
        result = self._run(ScriptedBackend(['{"fields": {}}']))
        field = result.fields["total_assets"]
        self.assertIs(field.status, Status.MISSING)
        self.assertIsNone(field.value)

    def test_a_truncated_answer_does_not_become_a_fabricated_absence(self):
        result = self._run(ScriptedBackend(['{"fields": {"total_assets": {"val']))
        field = result.fields["total_assets"]
        self.assertIs(field.status, Status.MISSING)
        self.assertIsNot(field.status, Status.ABSENT)

    def test_unparseable_response_is_an_error_not_a_silent_empty_row(self):
        result = self._run(ScriptedBackend(["I was unable to read this document."]))
        self.assertIs(result.fields["total_assets"].status, Status.ERROR)
        self.assertTrue(result.errors)

    def test_a_backend_failure_is_recorded(self):
        class Broken:
            info = ScriptedBackend(["{}"]).info

            def complete(self, system, user, *, json_schema=None):
                raise BackendError("connection reset")

        result = self._run(Broken())
        self.assertIs(result.fields["total_assets"].status, Status.ERROR)
        self.assertIn("connection reset", result.errors[0])

    def test_prose_wrapped_json_is_still_read(self):
        result = self._run(ScriptedBackend([
            "Here is what I found:\n```json\n"
            + response(total_assets=cell("EUR 48.216,4 million", ALPHA_ASSETS_SENTENCE))
            + "\n```"
        ]))
        self.assertIs(result.fields["total_assets"].status, Status.EXTRACTED)
        self.assertTrue(result.json_repairs)

    def test_rejected_values_are_excluded_from_the_dataset_row(self):
        result = self._run(ScriptedBackend([
            response(total_assets=cell("EUR 48.126,4 million", ALPHA_ASSETS_SENTENCE))
        ]))
        row = result.row()
        self.assertIsNone(row["total_assets"])
        self.assertEqual(row["total_assets__status"], "unsupported")


class TestSettings(unittest.TestCase):
    def setUp(self):
        self.schema = support.schema().subset(["total_assets"])
        self.doc = support.document("alpha_bank")

    def test_grounding_can_be_disabled(self):
        backend = ScriptedBackend([
            response(total_assets=cell(
                "EUR 48.216,4 million", "a passage that is not in the document at all"
            ))
        ])
        settings = ExtractionSettings(require_grounding=False)
        result = Extractor(self.schema, backend, settings=settings).extract(self.doc)
        self.assertIs(result.fields["total_assets"].status, Status.EXTRACTED)

    def test_value_support_can_be_disabled(self):
        backend = ScriptedBackend([
            response(total_assets=cell("EUR 48.126,4 million", ALPHA_ASSETS_SENTENCE))
        ])
        settings = ExtractionSettings(require_value_support=False)
        result = Extractor(self.schema, backend, settings=settings).extract(self.doc)
        field = result.fields["total_assets"]
        self.assertIs(field.status, Status.EXTRACTED)
        self.assertIn("not enforced", field.reason)

    def test_fields_are_batched(self):
        schema = support.schema()
        backend = ScriptedBackend(['{"fields": {}}'])
        settings = ExtractionSettings(fields_per_call=2)
        Extractor(schema, backend, settings=settings).extract(self.doc)
        self.assertEqual(backend.call_count, 3)  # six fields, two per call

    def test_a_single_call_covers_every_field_by_default(self):
        schema = support.schema()
        backend = ScriptedBackend(['{"fields": {}}'])
        Extractor(schema, backend).extract(self.doc)
        self.assertEqual(backend.call_count, 1)


class TestPromptContract(unittest.TestCase):
    def test_the_prompt_contains_the_document_and_the_field_names(self):
        schema = support.schema().subset(["total_assets", "auditor"])
        backend = ScriptedBackend(['{"fields": {}}'])
        Extractor(schema, backend).extract(support.document("alpha_bank"))

        system, user = backend.prompts[0]
        self.assertIn("COPY, DO NOT COMPUTE", system)
        self.assertIn("total_assets", user)
        self.assertIn("auditor", user)
        self.assertIn("Alpha Meridian Bank", user)

    def test_enum_choices_reach_the_prompt(self):
        schema = support.schema().subset(["auditor"])
        backend = ScriptedBackend(['{"fields": {}}'])
        Extractor(schema, backend).extract(support.document("alpha_bank"))
        _, user = backend.prompts[0]
        self.assertIn("KPMG", user)


class TestRuleBaseline(unittest.TestCase):
    """The offline baseline must run, and must not pretend to be good."""

    def test_it_completes_without_a_key_or_a_network(self):
        schema = support.schema()
        results = Extractor(schema, RuleBackend()).extract_many(support.documents())
        self.assertEqual(len(results), 2)
        for result in results:
            self.assertEqual(set(result.fields), set(schema.field_names))

    def test_it_finds_the_numeric_fields(self):
        schema = support.schema()
        result = Extractor(schema, RuleBackend()).extract(support.document("alpha_bank"))
        truth = support.truth()["alpha_bank"]
        self.assertAlmostEqual(result.fields["total_assets"].value, truth["total_assets"])
        self.assertAlmostEqual(result.fields["net_profit"].value, truth["net_profit"])

    def test_it_leaves_real_headroom_for_a_model(self):
        # If a regex baseline scored full marks, the schema would not be
        # measuring anything a language model is needed for.
        schema = support.schema()
        results = Extractor(schema, RuleBackend()).extract_many(support.documents())
        cells = sum(len(r.fields) for r in results)
        accepted = sum(r.accepted_count for r in results)
        self.assertLess(accepted / cells, 0.85)


class TestResultSerialisation(unittest.TestCase):
    def test_round_trip_through_json(self):
        schema = support.schema().subset(["total_assets"])
        backend = ScriptedBackend([
            response(total_assets=cell("EUR 48.216,4 million", ALPHA_ASSETS_SENTENCE))
        ])
        original = Extractor(schema, backend).extract(support.document("alpha_bank"))
        restored = DocumentResult.from_dict(json.loads(json.dumps(original.as_dict())))

        self.assertEqual(restored.sha256, original.sha256)
        self.assertEqual(restored.document_name, original.document_name)
        field, other = original.fields["total_assets"], restored.fields["total_assets"]
        self.assertEqual(other.status, field.status)
        self.assertEqual(other.value, field.value)
        self.assertEqual(other.page, field.page)
        self.assertEqual(other.span, field.span)

    def test_status_counts_add_up(self):
        schema = support.schema()
        result = Extractor(schema, RuleBackend()).extract(support.document("alpha_bank"))
        self.assertEqual(sum(result.status_counts().values()), len(result.fields))


if __name__ == "__main__":
    unittest.main()
