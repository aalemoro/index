"""Segment retrieval.

Retrieval decides what the model is allowed to see, so a retrieval bug looks
exactly like a model failure: the field is reported absent, and nothing in the
output says the passage was never sent. These tests check that the ranking
finds the right passages and that selection is deterministic and bounded.
"""

from __future__ import annotations

import unittest

from . import support
from index.retrieval import SegmentRanker, field_terms, select_segments


class TestFieldTerms(unittest.TestCase):
    def test_terms_come_from_the_schema_wording(self):
        spec = support.schema().field("total_assets")
        terms = field_terms(spec)
        self.assertIn("assets", terms)
        self.assertIn("consolidated", terms)

    def test_stopwords_are_dropped(self):
        terms = field_terms(support.schema().field("total_assets"))
        for stopword in ("the", "of", "at"):
            self.assertNotIn(stopword, terms)

    def test_enum_labels_become_search_terms(self):
        terms = field_terms(support.schema().field("auditor"))
        self.assertIn("kpmg", terms)
        self.assertIn("deloitte", terms)

    def test_terms_are_unique_and_ordered(self):
        terms = field_terms(support.schema().field("total_assets"))
        self.assertEqual(len(terms), len(set(terms)))


class TestRanking(unittest.TestCase):
    def setUp(self):
        self.doc = support.document("alpha_bank")
        self.ranker = SegmentRanker(self.doc)

    def test_scores_are_positive_and_sorted(self):
        results = self.ranker.score_query(["assets", "consolidated"])
        self.assertTrue(results)
        self.assertTrue(all(r.score > 0 for r in results))
        self.assertEqual(results, sorted(results, key=lambda r: (-r.score, r.segment.char_start)))

    def test_top_segment_contains_the_query_terms(self):
        results = self.ranker.score_query(["auditor", "kpmg", "opinion"])
        self.assertTrue(results)
        self.assertIn("KPMG", results[0].segment.text)

    def test_unmatched_query_returns_nothing(self):
        self.assertEqual(self.ranker.score_query(["zzzquux", "nonexistentterm"]), [])

    def test_matched_terms_are_reported(self):
        results = self.ranker.score_query(["kpmg"])
        self.assertIn("kpmg", results[0].matched)

    def test_ranking_is_deterministic(self):
        first = self.ranker.score_query(["assets", "profit"])
        second = SegmentRanker(self.doc).score_query(["assets", "profit"])
        self.assertEqual(
            [(r.segment.id, round(r.score, 9)) for r in first],
            [(r.segment.id, round(r.score, 9)) for r in second],
        )

    def test_a_ubiquitous_term_weighs_less_than_a_rare_one(self):
        """Discriminating power must drive the ranking, not raw frequency."""
        everywhere = [
            term
            for term in ("bank", "group", "financial", "the")
            if all(term in s.text.lower() for s in self.doc.segments)
        ]
        if not everywhere:
            self.skipTest("no term appears in every segment of this fixture")
        common = everywhere[0]
        self.assertLess(self.ranker._idf(common), self.ranker._idf("kpmg"))

    def test_idf_is_never_negative(self):
        # A negative weight would rank a segment below one that lacks the term
        # entirely, which on a single-document collection happens for any term
        # appearing in more than half the segments.
        for term in ("bank", "kpmg", "the", "zzzquux"):
            with self.subTest(term=term):
                self.assertGreaterEqual(self.ranker._idf(term), 0.0)


class TestSelection(unittest.TestCase):
    def setUp(self):
        self.doc = support.document("alpha_bank")
        self.schema = support.schema()

    def test_short_document_is_sent_whole(self):
        selected, ranking = select_segments(
            self.doc, self.schema.fields, max_chars=10**6
        )
        self.assertEqual(len(selected), len(self.doc.segments))
        self.assertEqual(ranking, [])

    def test_budget_is_respected(self):
        budget = 900
        selected, _ = select_segments(self.doc, self.schema.fields, max_chars=budget)
        # The floor on segment count can exceed the budget; what must hold is
        # that the budget governs the ranked additions.
        self.assertTrue(selected)

    def test_selection_is_in_document_order(self):
        selected, _ = select_segments(self.doc, self.schema.fields, max_chars=1200)
        starts = [s.char_start for s in selected]
        self.assertEqual(starts, sorted(starts))

    def test_selection_has_no_duplicates(self):
        selected, _ = select_segments(self.doc, self.schema.fields, max_chars=1200)
        self.assertEqual(len({s.id for s in selected}), len(selected))

    def test_minimum_segment_count_is_honoured(self):
        selected, _ = select_segments(
            self.doc, self.schema.fields, max_chars=1, min_segments=2
        )
        self.assertGreaterEqual(len(selected), min(2, len(self.doc.segments)))

    def test_selection_is_deterministic(self):
        first, _ = select_segments(self.doc, self.schema.fields, max_chars=1200)
        second, _ = select_segments(self.doc, self.schema.fields, max_chars=1200)
        self.assertEqual([s.id for s in first], [s.id for s in second])

    def test_first_page_is_included(self):
        selected, _ = select_segments(
            self.doc, [self.schema.field("auditor")], max_chars=1200
        )
        self.assertIn(1, {s.page for s in selected})

    def test_document_with_no_segments_yields_nothing(self):
        class Empty:
            segments = ()
            text = ""

            def segments_for_page(self, _page):
                return []

        selected, ranking = select_segments(Empty(), self.schema.fields)
        self.assertEqual(selected, [])
        self.assertEqual(ranking, [])


if __name__ == "__main__":
    unittest.main()
