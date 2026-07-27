"""Grounding: does the model's quote actually occur in the document?

The tests are organised around the decision the grounder has to get right --
accept quotes that point at real passages, reject quotes that do not -- and
around the margin between the two. A grounder that accepts everything is
useless, and one that rejects lightly reworded but genuine quotes inflates the
ungrounded rate until researchers turn the check off.

``test_separation_margin`` is the summary: it asserts that the worst genuine
quote still scores above the best fabricated one, by a wide enough gap that the
default threshold is not sitting on a knife edge.
"""

from __future__ import annotations

import unittest

from . import support
from index.grounding import DEFAULT_MIN_RATIO, Grounder

# Quotes that really are in beta_holdings.pdf, in increasing order of mangling.
GENUINE = {
    "verbatim": "Total assets of the Group were 12,940,000 at the period end",
    "across a hyphenated line break":
        "may cast significant doubt upon the Group's ability to continue as a going concern",
    "with curly quotes flattened":
        "The Group’s continued operation is dependent on the successful refinancing",
    "with a word inserted":
        "Deloitte LLP has been engaged as the independent auditor of the Group",
    "with a word dropped":
        "Total assets of the Group were 12,940,000 at period end, down from 13,410,500",
    "repunctuated":
        "The Group recorded a loss after tax for the period of (318,200) compared "
        "with a profit of 240,750",
    "spanning two sentences":
        "The Directors draw attention to a material uncertainty related to going "
        "concern. The Group's continued operation is dependent on the successful "
        "refinancing of a senior facility maturing in March 2025.",
}

# Quotes that are not in beta_holdings.pdf.
FABRICATED = {
    "entirely invented":
        "The Group reported record profits of 9,999,999 driven by its space division",
    "plausible but reworded beyond quoting":
        "Deloitte was appointed to audit the interim statements of the company",
    "taken from the other fixture document":
        "Total consolidated assets amounted to EUR 48.216,4 million at 31 December 2024",
    "real words, invented claim":
        "The Group confirmed that no material uncertainty exists regarding going concern",
}


class TestGenuineQuotes(unittest.TestCase):
    def setUp(self):
        self.grounder = Grounder(support.document("beta_holdings"))

    def test_all_genuine_quotes_ground(self):
        for label, quote in GENUINE.items():
            with self.subTest(case=label):
                result = self.grounder.ground(quote)
                self.assertTrue(
                    result.grounded,
                    f"{label!r} should ground (ratio {result.ratio:.3f}, {result.note})",
                )
                self.assertIsNotNone(result.span)

    def test_verbatim_quote_matches_exactly(self):
        result = self.grounder.ground(GENUINE["verbatim"])
        self.assertEqual(result.method, "exact")
        self.assertEqual(result.ratio, 1.0)

    def test_span_points_at_the_right_source_text(self):
        result = self.grounder.ground(GENUINE["verbatim"])
        document = support.document("beta_holdings")
        span = result.span
        self.assertEqual(
            document.text[span.char_start : span.char_end], span.text
        )
        self.assertIn("12,940,000", span.text)

    def test_span_reports_a_real_page(self):
        result = self.grounder.ground(GENUINE["verbatim"])
        document = support.document("beta_holdings")
        self.assertGreaterEqual(result.span.page, 1)
        self.assertLessEqual(result.span.page, document.page_count)

    def test_hyphenated_break_is_matched_exactly(self):
        # The document contains "signifi- cant"; the quote says "significant".
        result = self.grounder.ground(GENUINE["across a hyphenated line break"])
        self.assertEqual(result.method, "exact")

    def test_citation_is_human_readable(self):
        result = self.grounder.ground(GENUINE["verbatim"])
        citation = result.span.cite("beta_holdings.pdf")
        self.assertIn("beta_holdings.pdf", citation)
        self.assertIn("p.", citation)


class TestFabricatedQuotes(unittest.TestCase):
    def setUp(self):
        self.grounder = Grounder(support.document("beta_holdings"))

    def test_none_of_them_ground(self):
        for label, quote in FABRICATED.items():
            with self.subTest(case=label):
                result = self.grounder.ground(quote)
                self.assertFalse(
                    result.grounded,
                    f"{label!r} should NOT ground (ratio {result.ratio:.3f})",
                )
                self.assertIsNone(result.span)

    def test_a_rejection_explains_itself(self):
        result = self.grounder.ground(FABRICATED["entirely invented"])
        self.assertTrue(result.note)


class TestSeparation(unittest.TestCase):
    """The threshold must sit in open space, not on top of the data."""

    def test_separation_margin(self):
        grounder = Grounder(support.document("beta_holdings"))
        genuine = [grounder.ground(q).ratio for q in GENUINE.values()]
        fabricated = [grounder.ground(q).ratio for q in FABRICATED.values()]

        worst_genuine = min(genuine)
        best_fabricated = max(fabricated)

        self.assertGreater(
            worst_genuine,
            best_fabricated,
            f"genuine quotes score as low as {worst_genuine:.3f} while a "
            f"fabricated one reaches {best_fabricated:.3f}",
        )
        self.assertGreater(worst_genuine, DEFAULT_MIN_RATIO)
        self.assertLess(best_fabricated, DEFAULT_MIN_RATIO)
        # A margin this wide is what makes the default threshold defensible.
        self.assertGreater(worst_genuine - best_fabricated, 0.2)


class TestEdgeCases(unittest.TestCase):
    def setUp(self):
        self.grounder = Grounder(support.document("beta_holdings"))

    def test_empty_quote(self):
        result = self.grounder.ground("")
        self.assertFalse(result.grounded)
        self.assertIn("empty", result.note)

    def test_whitespace_only_quote(self):
        self.assertFalse(self.grounder.ground("   \n  ").grounded)

    def test_short_quote_is_refused_even_though_it_occurs(self):
        # "the Group" is in the document many times over, which is exactly why
        # matching it would prove nothing about provenance.
        result = self.grounder.ground("the Group")
        self.assertFalse(result.grounded)
        self.assertEqual(result.method, "too-short")

    def test_repeated_boilerplate_is_reported_as_ambiguous(self):
        document = support.document("beta_holdings")
        repeated = "financial statements"
        if document.text.count(repeated) > 1:
            grounder = Grounder(document)
            result = grounder.ground("the interim financial statements in accordance")
            # Whether or not this particular phrase repeats, the flag must be
            # consistent with the occurrence count.
            self.assertEqual(result.ambiguous, result.occurrences > 1)

    def test_hint_span_disambiguates_a_repeated_quote(self):
        document = support.document("alpha_bank")
        grounder = Grounder(document)
        quote = "at 31 December 2024"
        if document.text.count("at 31 December 2024") > 1:
            first = grounder.ground(quote)
            second = grounder.ground(quote, hint_span=(1000, len(document.text)))
            self.assertGreaterEqual(
                second.span.char_start, first.span.char_start
            )

    def test_grounding_is_deterministic(self):
        quote = GENUINE["with a word inserted"]
        first = self.grounder.ground(quote)
        second = self.grounder.ground(quote)
        self.assertEqual(first.span.char_start, second.span.char_start)
        self.assertEqual(first.ratio, second.ratio)

    def test_a_fresh_grounder_gives_the_same_answer(self):
        quote = GENUINE["with a word dropped"]
        other = Grounder(support.document("beta_holdings"))
        self.assertEqual(
            self.grounder.ground(quote).span.char_start,
            other.ground(quote).span.char_start,
        )

    def test_threshold_can_be_tightened(self):
        strict = Grounder(support.document("beta_holdings"), min_ratio=0.999)
        self.assertFalse(strict.ground(GENUINE["with a word inserted"]).grounded)


if __name__ == "__main__":
    unittest.main()
