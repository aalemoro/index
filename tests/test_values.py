"""Typed value parsing and evidence support.

Most of these cases come from things that actually appear in filings and that a
naive ``float(x.replace(",", ""))`` gets wrong: European grouping, accounting
negatives, scale words, and a scale declared once in a column header.

The evidence-support tests are the important ones. They are what stops a model
quoting the right sentence and reporting the wrong number.
"""

from __future__ import annotations

import unittest

from index.schema import FieldSpec
from index.values import (
    coerce,
    numbers_in,
    parse_boolean,
    parse_date,
    parse_number,
    supports_value,
)


def field(**kwargs) -> FieldSpec:
    kwargs.setdefault("name", "x")
    return FieldSpec(**kwargs)


class TestNumberParsing(unittest.TestCase):
    CASES = [
        ("1234", 1234.0),
        ("1,234.56", 1234.56),            # US grouping
        ("1.234,56", 1234.56),            # European grouping
        ("1 234 567", 1234567.0),         # space grouping
        ("1.234.567,89", 1234567.89),     # repeated European grouping
        ("12,940,000", 12940000.0),       # repeated US grouping
        ("-45.5", -45.5),
        ("−45.5", -45.5),                 # unicode minus
        ("(1,234)", -1234.0),             # accounting negative
        ("EUR 1,284.6", 1284.6),
        ("$1.2bn", 1.2e9),
        ("1.2 billion", 1.2e9),
        ("3 million", 3e6),
        ("450k", 450_000.0),
        ("1.284,6 milioni", 1_284_600_000.0),
    ]

    def test_parses(self):
        for raw, expected in self.CASES:
            with self.subTest(raw=raw):
                result = parse_number(raw)
                self.assertTrue(result.ok, result.error)
                self.assertAlmostEqual(result.value, expected, places=6)

    def test_single_separator_with_three_digit_tail_is_flagged_ambiguous(self):
        # "1,234" is 1234 under US convention and 1.234 under European. It is
        # read as grouping, but the ambiguity is surfaced rather than hidden.
        result = parse_number("1,234")
        self.assertEqual(result.value, 1234.0)
        self.assertTrue(result.ambiguous)
        self.assertIn("ambiguous", result.note)

    def test_unambiguous_decimal_is_not_flagged(self):
        result = parse_number("1,25")
        self.assertAlmostEqual(result.value, 1.25)
        self.assertFalse(result.ambiguous)

    def test_converts_to_requested_unit(self):
        self.assertAlmostEqual(
            parse_number("1.2 billion", unit="millions").value, 1200.0
        )
        self.assertAlmostEqual(
            parse_number("EUR 48.216,4 million", unit="millions").value, 48216.4
        )

    def test_percent(self):
        self.assertAlmostEqual(parse_number("15,4%").value, 15.4)

    def test_percent_rejected_where_a_level_is_expected(self):
        result = parse_number("15,4%", allow_percent=False)
        self.assertFalse(result.ok)
        self.assertIn("percentage", result.error)

    def test_default_scale_applies_only_without_an_inline_scale_word(self):
        # The document declares "in thousands of pounds" in a column header.
        self.assertAlmostEqual(
            parse_number("12,940,000", unit="millions", default_scale="thousands").value,
            12940.0,
        )
        # An inline scale word always wins over the declared default.
        self.assertAlmostEqual(
            parse_number("1.2 billion", unit="millions", default_scale="thousands").value,
            1200.0,
        )

    def test_default_scale_is_recorded_in_the_note(self):
        result = parse_number("12,940,000", unit="millions", default_scale="thousands")
        self.assertIn("thousands", result.note)

    def test_rejects_non_numbers(self):
        for raw in ["", "   ", "not a number", None]:
            with self.subTest(raw=raw):
                self.assertFalse(parse_number(raw).ok)

    def test_unknown_unit_is_an_error(self):
        self.assertFalse(parse_number("100", unit="furlongs").ok)

    def test_scale_word_must_be_a_whole_word(self):
        # "metres" must not be read as the scale word "m".
        self.assertAlmostEqual(parse_number("1,234 metres").value, 1234.0)


class TestDateParsing(unittest.TestCase):
    CASES = [
        ("2024-12-31", "2024-12-31"),
        ("31 December 2024", "2024-12-31"),
        ("31st December, 2024", "2024-12-31"),
        ("December 31, 2024", "2024-12-31"),
        ("30 June 2024", "2024-06-30"),
        ("31 dicembre 2024", "2024-12-31"),
        ("31/12/2024", "2024-12-31"),
        ("25/03/24", "2024-03-25"),
    ]

    def test_parses(self):
        for raw, expected in self.CASES:
            with self.subTest(raw=raw):
                result = parse_date(raw)
                self.assertTrue(result.ok, result.error)
                self.assertEqual(result.value, expected)

    def test_dayfirst_controls_ambiguous_numeric_dates(self):
        self.assertEqual(parse_date("05/03/2024", dayfirst=True).value, "2024-03-05")
        self.assertEqual(parse_date("05/03/2024", dayfirst=False).value, "2024-05-03")

    def test_ambiguous_numeric_date_is_flagged(self):
        self.assertTrue(parse_date("05/03/2024").ambiguous)

    def test_unambiguous_numeric_date_is_not_flagged(self):
        self.assertFalse(parse_date("25/03/2024").ambiguous)

    def test_impossible_date_is_rejected(self):
        self.assertFalse(parse_date("31 February 2024").ok)

    def test_prose_without_a_date_is_rejected(self):
        self.assertFalse(parse_date("some prose with no date in it").ok)


class TestBooleanAndEnum(unittest.TestCase):
    def test_true_words(self):
        for raw in ["true", "Yes", "1", "sì", "vero"]:
            with self.subTest(raw=raw):
                self.assertIs(parse_boolean(raw).value, True)

    def test_false_words(self):
        for raw in ["false", "No", "0", "falso"]:
            with self.subTest(raw=raw):
                self.assertIs(parse_boolean(raw).value, False)

    def test_rejects_anything_else(self):
        self.assertFalse(parse_boolean("maybe").ok)

    def test_enum_is_case_insensitive(self):
        spec = field(type="enum", choices=["Deloitte", "KPMG"])
        self.assertEqual(coerce("kpmg", spec).value, "KPMG")

    def test_enum_rejects_an_unknown_label(self):
        spec = field(type="enum", choices=["Deloitte", "KPMG"])
        self.assertFalse(coerce("Grant Thornton", spec).ok)

    def test_enum_accepts_an_unambiguous_prefix(self):
        spec = field(type="enum", choices=["Deloitte", "KPMG"])
        result = coerce("Deloi", spec)
        self.assertEqual(result.value, "Deloitte")
        self.assertIn("prefix", result.note)


class TestCoerce(unittest.TestCase):
    def test_integer_rejects_a_fractional_value(self):
        self.assertFalse(coerce("12.5", field(type="integer")).ok)

    def test_integer_accepts_a_whole_value(self):
        self.assertEqual(coerce("12", field(type="integer")).value, 12)

    def test_string_is_trimmed(self):
        self.assertEqual(coerce("  Alpha Bank  ", field(type="string")).value, "Alpha Bank")

    def test_none_is_rejected(self):
        self.assertFalse(coerce(None, field(type="string")).ok)


class TestEvidenceSupport(unittest.TestCase):
    def test_number_supported_by_its_passage(self):
        spec = field(type="currency", unit="millions")
        parsed = coerce("EUR 48.216,4 million", spec)
        ok, why = supports_value(
            parsed, "Total assets amounted to EUR 48.216,4 million at year end", spec
        )
        self.assertTrue(ok, why)

    def test_transposed_digits_are_caught(self):
        """The whole point of the check: right sentence, wrong number."""
        spec = field(type="currency", unit="millions")
        parsed = coerce("EUR 48.126,4 million", spec)  # 216 -> 126
        ok, why = supports_value(
            parsed, "Total assets amounted to EUR 48.216,4 million at year end", spec
        )
        self.assertFalse(ok)
        self.assertIn("48216", why.replace(",", ""))

    def test_sign_error_is_caught(self):
        spec = field(type="currency", unit="millions", source_scale="thousands")
        parsed = coerce("318,200", spec)  # document says (318,200), i.e. negative
        ok, _ = supports_value(
            parsed, "a loss after tax for the period of (318,200)", spec
        )
        self.assertFalse(ok)

    def test_a_figure_from_the_prior_year_column_still_counts_as_supported(self):
        # Both figures are in the passage, so the check cannot distinguish
        # them. Choosing between them is what `guidance` is for, and getting it
        # wrong is what the validation sample measures. Documented, not hidden.
        spec = field(type="currency", unit="millions")
        passage = "assets were EUR 48.216,4 million against EUR 45.902,1 million"
        ok, _ = supports_value(coerce("EUR 45.902,1 million", spec), passage, spec)
        self.assertTrue(ok)

    def test_declared_source_scale_is_accepted_but_reported(self):
        spec = field(type="currency", unit="millions", source_scale="thousands")
        parsed = coerce("12,940,000", spec)
        ok, why = supports_value(
            parsed, "Total assets of the Group were 12,940,000 at the period end", spec
        )
        self.assertTrue(ok)
        self.assertIn("source_scale", why)

    def test_a_figure_read_at_face_value_needs_no_caveat(self):
        # With no declared convention there is nothing to caveat, and firing on
        # every ordinary figure would train users to ignore the flag.
        spec = field(type="currency", unit="units")
        parsed = coerce("48,216", spec)
        ok, why = supports_value(parsed, "Revenue rose to EUR 48,216 in the period", spec)
        self.assertTrue(ok)
        self.assertEqual(why, "")

    def test_a_thousandfold_error_is_no_longer_absorbed(self):
        # The check exists for exactly this. Offering every conventional scale
        # as an admissible reading made a 1000x error match something.
        spec = field(type="currency", unit="millions", source_scale="thousands")
        evidence = "Total assets of the Group were 12,940,000 at the period end"
        self.assertTrue(supports_value(coerce("12,940,000", spec), evidence, spec)[0])
        for wrong in ("12,940", "12,940,000,000"):
            with self.subTest(value=wrong):
                self.assertFalse(supports_value(coerce(wrong, spec), evidence, spec)[0])

    def test_a_percentage_cannot_support_a_level(self):
        spec = field(type="currency", unit="units")
        parsed = coerce("5", spec)
        ok, _ = supports_value(
            parsed, "an increase of 5,0 per cent over the prior year", spec
        )
        self.assertFalse(ok)

    def test_date_supported_by_its_passage(self):
        spec = field(type="date")
        parsed = coerce("31 December 2024", spec)
        self.assertTrue(supports_value(parsed, "at 31 December 2024, compared with", spec)[0])

    def test_date_absent_from_passage_is_rejected(self):
        spec = field(type="date")
        parsed = coerce("31 December 2023", spec)
        ok, _ = supports_value(parsed, "at 31 December 2024, compared with", spec)
        self.assertFalse(ok)

    def test_date_found_later_in_a_long_passage(self):
        spec = field(type="date")
        parsed = coerce("12 March 2025", spec)
        passage = (
            "The consolidated financial statements have been audited by KPMG, "
            "which issued an unqualified opinion on 12 March 2025."
        )
        self.assertTrue(supports_value(parsed, passage, spec)[0])

    def test_string_must_appear_in_the_passage(self):
        spec = field(type="string")
        parsed = coerce("Alpha Meridian Bank", spec)
        self.assertTrue(
            supports_value(parsed, "The reporting entity is Alpha Meridian Bank", spec)[0]
        )
        self.assertFalse(
            supports_value(parsed, "A completely unrelated sentence", spec)[0]
        )

    def test_empty_evidence_never_supports_anything(self):
        spec = field(type="string")
        self.assertFalse(supports_value(coerce("Alpha", spec), "", spec)[0])

    def test_unparsed_value_never_supports_anything(self):
        spec = field(type="currency")
        parsed = coerce("not a number", spec)
        self.assertFalse(supports_value(parsed, "assets were 100", spec)[0])


class TestNumbersIn(unittest.TestCase):
    def test_inline_scale_word_produces_an_inline_reading(self):
        readings = numbers_in("assets of EUR 1.2 billion", unit="millions")
        inline = [round(v, 6) for v, is_inline in readings if is_inline]
        self.assertIn(1200.0, inline)

    def test_bare_figure_yields_only_assumed_readings(self):
        readings = numbers_in("assets of 12,940,000", unit="millions")
        self.assertTrue(readings)
        self.assertTrue(all(not is_inline for _, is_inline in readings))

    def test_declared_source_scale_is_among_the_readings(self):
        readings = numbers_in(
            "assets of 12,940,000", unit="millions", default_scale="thousands"
        )
        values = [round(v, 6) for v, _ in readings]
        self.assertIn(12940.0, values)


if __name__ == "__main__":
    unittest.main()
