"""Normalisation and the offset map.

The offset map is the load-bearing part. If it is wrong by even one character
then every citation Index emits points at the wrong place, and it does so
silently -- the span still exists, it just contains different text. These tests
therefore check the round trip (normalise, find, map back, compare against the
original substring) rather than only checking the normalised output.
"""

from __future__ import annotations

import unittest

from index.textnorm import normalize, normalize_quote


class TestNormalisation(unittest.TestCase):
    def test_collapses_whitespace(self):
        self.assertEqual(normalize("a   b\n\n c\t d").text, "a b c d")

    def test_strips_leading_and_trailing_whitespace(self):
        self.assertEqual(normalize("   hello world   ").text, "hello world")

    def test_folds_curly_quotes_and_dashes(self):
        self.assertEqual(
            normalize("the Group’s “assets” – 2024").text,
            'the group\'s "assets" - 2024',
        )

    def test_expands_ligatures(self):
        self.assertEqual(normalize("the ﬁrm conﬂict").text, "the firm conflict")

    def test_deletes_soft_hyphens_and_zero_width_characters(self):
        self.assertEqual(normalize("regu­lation​ test").text, "regulation test")

    def test_rejoins_line_wrap_hyphenation_across_newline(self):
        self.assertEqual(normalize("signifi-\ncant doubt").text, "significant doubt")

    def test_rejoins_line_wrap_hyphenation_across_space(self):
        self.assertEqual(normalize("signifi- cant doubt").text, "significant doubt")

    def test_keeps_suspended_hyphenation(self):
        # "pre- and post-crisis" must not collapse into "preand post-crisis".
        self.assertEqual(normalize("pre- and post-crisis").text, "pre- and post-crisis")
        self.assertEqual(normalize("short- to medium-term").text, "short- to medium-term")

    def test_keeps_intraword_hyphen(self):
        self.assertEqual(normalize("cost-to-income ratio").text, "cost-to-income ratio")

    def test_does_not_join_across_a_leading_hyphen(self):
        # A hyphen that starts a token is a dash or a bullet, not a word break.
        self.assertEqual(normalize("assets - liabilities").text, "assets - liabilities")

    def test_casefold_is_applied_by_default(self):
        self.assertEqual(normalize("KPMG S.p.A.").text, "kpmg s.p.a.")

    def test_casefold_can_be_disabled(self):
        self.assertEqual(normalize("KPMG", casefold=False).text, "KPMG")

    def test_empty_input(self):
        result = normalize("")
        self.assertEqual(result.text, "")
        self.assertEqual(result.offsets, ())

    def test_whitespace_only_input(self):
        self.assertEqual(normalize("   \n\t  ").text, "")

    def test_is_idempotent(self):
        """Normalising twice must give the same result as normalising once.

        If it did not, a quote (normalised once) and document text (normalised
        once) would agree, but any code path that normalised twice would stop
        matching -- the sort of bug that only appears on real documents.
        """
        source = "Total  assets — EUR 1.284,6 million\nat 31 December"
        once = normalize(source).text
        self.assertEqual(normalize(once).text, once)


class TestOffsetMap(unittest.TestCase):
    def test_offset_map_has_one_entry_per_character(self):
        result = normalize("The  Group’s total assets")
        self.assertEqual(len(result.offsets), len(result.text))

    def test_offsets_are_within_the_source(self):
        source = "The  Group’s total assets"
        result = normalize(source)
        for offset in result.offsets:
            self.assertGreaterEqual(offset, 0)
            self.assertLess(offset, len(source))

    def test_offsets_are_monotonic(self):
        result = normalize("Total   assets — EUR 1.284,6 million\nat year end")
        self.assertEqual(list(result.offsets), sorted(result.offsets))

    def test_span_round_trip_recovers_the_source_substring(self):
        source = "Total consolidated assets amounted to EUR 48.216,4 million at 31 December."
        result = normalize(source)
        needle = "eur 48.216,4 million"
        start = result.text.find(needle)
        self.assertNotEqual(start, -1)
        lo, hi = result.to_source_span(start, start + len(needle))
        self.assertEqual(source[lo:hi], "EUR 48.216,4 million")

    def test_span_round_trip_across_collapsed_whitespace(self):
        source = "Total   consolidated\n\nassets   were   high"
        result = normalize(source)
        needle = "consolidated assets"
        start = result.text.find(needle)
        lo, hi = result.to_source_span(start, start + len(needle))
        self.assertEqual(normalize_quote(source[lo:hi]), needle)

    def test_span_round_trip_across_a_ligature(self):
        source = "the ﬁrm reported"
        result = normalize(source)
        start = result.text.find("firm")
        lo, hi = result.to_source_span(start, start + 4)
        self.assertEqual(source[lo:hi], "ﬁrm")

    def test_span_round_trip_across_rejoined_hyphenation(self):
        source = "a signifi-\ncant doubt arises"
        result = normalize(source)
        start = result.text.find("significant")
        lo, hi = result.to_source_span(start, start + len("significant"))
        self.assertEqual(source[lo:hi], "signifi-\ncant")

    def test_span_to_end_of_text(self):
        source = "assets were high"
        result = normalize(source)
        lo, hi = result.to_source_span(0, len(result.text))
        self.assertEqual(source[lo:hi], source)

    def test_out_of_range_span_is_clamped(self):
        result = normalize("short text")
        lo, hi = result.to_source_span(-5, 999)
        self.assertGreaterEqual(lo, 0)
        self.assertLess(lo, hi)
        self.assertLessEqual(hi, len("short text"))

    def test_empty_text_span_is_safe(self):
        self.assertEqual(normalize("").to_source_span(0, 5), (0, 0))


class TestNormalizeQuote(unittest.TestCase):
    CASES = [
        ("EUR 1.284,6 million", "eur 1.284,6 million"),
        ("The  Group’s\nassets", "the group's assets"),
        ("“material uncertainty”", '"material uncertainty"'),
        ("signifi-\ncant", "significant"),
    ]

    def test_cases(self):
        for raw, expected in self.CASES:
            with self.subTest(raw=raw):
                self.assertEqual(normalize_quote(raw), expected)


if __name__ == "__main__":
    unittest.main()
