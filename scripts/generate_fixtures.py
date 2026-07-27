#!/usr/bin/env python3
"""Generate the golden fixtures that keep the Swift engine honest.

The macOS app does not call the Python package. It reimplements the same
engine natively, because shipping an interpreter inside a sandboxed App Store
build is a bad trade. That leaves an obvious hazard: two implementations of a
measurement instrument that are supposed to agree, and nothing checking that
they do.

This script closes it. It runs the Python reference over a fixed battery of
inputs -- the awkward ones, chosen because they are where two implementations
diverge -- and writes the answers into a Swift source file. The XCTest suite
asserts the Swift engine reproduces every one of them. If someone changes the
normalisation rules, the number parser or the similarity metric on either side
without changing the other, the Swift tests fail.

Usage:

    python scripts/generate_fixtures.py           # write IndexTests/GoldenFixtures.swift
    python scripts/generate_fixtures.py --check   # fail if the file is out of date

The ``--check`` mode runs in CI, so the fixtures cannot drift silently.
"""

from __future__ import annotations

import argparse
import difflib
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from index.grounding import Grounder  # noqa: E402
from index.retrieval import BM25_B, BM25_K1  # noqa: E402
from index.schema import FieldSpec  # noqa: E402
from index.textnorm import normalize, normalize_quote  # noqa: E402
from index.values import coerce, parse_date, parse_number, supports_value  # noqa: E402

OUTPUT = ROOT / "IndexTests" / "GoldenFixtures.swift"


# =============================================================================
# The battery
# =============================================================================

NORMALISATION_CASES = [
    "The  Group’s “assets” – 2024",
    "the ﬁrm conﬂict",
    "regu­lation​ test",
    "signifi-\ncant doubt",
    "signifi- cant doubt",
    "pre- and post-crisis",
    "short- to medium-term",
    "cost-to-income ratio",
    "assets - liabilities",
    "Total   consolidated\n\nassets   were   high",
    "EUR 1.284,6 million",
    "KPMG S.p.A.",
    "  leading and trailing  ",
    "",
    "   \n\t  ",
    "a non‑breaking line",
    "ellipsis… and prime′",
]

SPAN_CASES = [
    ("Total consolidated assets amounted to EUR 48.216,4 million at 31 December.",
     "eur 48.216,4 million"),
    ("Total   consolidated\n\nassets   were   high", "consolidated assets"),
    ("the ﬁrm reported", "firm"),
    ("a signifi-\ncant doubt arises", "significant"),
    ("assets were high", "assets were high"),
]

NUMBER_CASES = [
    ("1234", "units", ""),
    ("1,234.56", "units", ""),
    ("1.234,56", "units", ""),
    ("1 234 567", "units", ""),
    ("1.234.567,89", "units", ""),
    ("12,940,000", "units", ""),
    ("-45.5", "units", ""),
    ("−45.5", "units", ""),
    ("(1,234)", "units", ""),
    ("EUR 1,284.6", "units", ""),
    ("$1.2bn", "units", ""),
    ("1.2 billion", "millions", ""),
    ("3 million", "units", ""),
    ("450k", "units", ""),
    ("1.284,6 milioni", "units", ""),
    ("EUR 48.216,4 million", "millions", ""),
    ("12,940,000", "millions", "thousands"),
    ("(318,200)", "millions", "thousands"),
    ("1.2 billion", "millions", "thousands"),
    ("1,234 metres", "units", ""),
    ("15,4%", "percent", ""),
    ("1,234", "units", ""),
    ("1,25", "units", ""),
]

DATE_CASES = [
    ("2024-12-31", True),
    ("31 December 2024", True),
    ("31st December, 2024", True),
    ("December 31, 2024", True),
    ("30 June 2024", True),
    ("31 dicembre 2024", True),
    ("31/12/2024", True),
    ("25/03/24", True),
    ("05/03/2024", True),
    ("05/03/2024", False),
    ("31 February 2024", True),
    ("no date at all", True),
]

SIMILARITY_CASES = [
    ("total assets of the group were 12,940,000 at the period end",
     "total assets of the group were 12,940,000 at the period end"),
    ("deloitte llp has been engaged as independent auditor of the group",
     "deloitte llp has been engaged as the independent auditor of the group"),
    ("the group recorded a loss after tax for the period of (318,200), compared",
     "the group recorded a loss after tax for the period of (318,200) compared"),
    ("beta holdings plc is a diversified financial services group",
     "the bank operates a fleet of submarines in the baltic sea"),
    ("abcdefghij", "abcdefghij"),
    ("abcdefghij", "abcdefXghij"),
    ("", "abc"),
]

SUPPORT_CASES = [
    # (value, evidence, field kwargs)
    ("EUR 48.216,4 million",
     "Total assets amounted to EUR 48.216,4 million at year end",
     {"type": "currency", "unit": "millions"}),
    ("EUR 48.126,4 million",
     "Total assets amounted to EUR 48.216,4 million at year end",
     {"type": "currency", "unit": "millions"}),
    ("12,940,000",
     "Total assets of the Group were 12,940,000 at the period end",
     {"type": "currency", "unit": "millions", "source_scale": "thousands"}),
    ("318,200",
     "a loss after tax for the period of (318,200)",
     {"type": "currency", "unit": "millions", "source_scale": "thousands"}),
    ("31 December 2024", "at 31 December 2024, compared with", {"type": "date"}),
    ("31 December 2023", "at 31 December 2024, compared with", {"type": "date"}),
    ("Alpha Meridian Bank", "The reporting entity is Alpha Meridian Bank",
     {"type": "string"}),
    ("Alpha Meridian Bank", "A completely unrelated sentence", {"type": "string"}),
]

GROUNDING_DOCUMENT = """\
Beta Holdings PLC

Interim Report and Financial Statements, 30 June 2024

Beta Holdings PLC is a diversified financial services group registered in
England and Wales. These interim financial statements cover the six-month
period ended 30 June 2024.

Statement of financial position (in thousands of pounds)

Total assets of the Group were 12,940,000 at the period end, down from
13,410,500 at 31 December 2023.

The Group recorded a loss after tax for the period of (318,200), compared with
a profit of 240,750 in the corresponding period of the prior year.

The Directors draw attention to a material uncertainty related to going
concern. These conditions indicate the existence of a material uncertainty
which may cast signifi-
cant doubt upon the Group's ability to continue as a going concern.

Deloitte LLP has been engaged as independent auditor of the Group and has
performed a review of these interim financial statements.
"""

GROUNDING_QUOTES = [
    "Total assets of the Group were 12,940,000 at the period end",
    "may cast significant doubt upon the Group's ability to continue as a going concern",
    "The Group’s ability to continue as a going concern",
    "Deloitte LLP has been engaged as the independent auditor of the Group",
    "Total assets of the Group were 12,940,000 at period end, down from 13,410,500",
    "The Group reported record profits of 9,999,999 driven by its space division",
    "Total consolidated assets amounted to EUR 48.216,4 million at 31 December 2024",
    "the Group",
    "",
]


# =============================================================================
# Rendering
# =============================================================================


def swift_string(value: str) -> str:
    """Render a Python string as a Swift string literal.

    Non-ASCII is emitted as ``\\u{...}`` escapes rather than raw characters, so
    the generated file is pure ASCII and cannot be corrupted by an editor
    re-encoding it -- which would silently change what the tests assert.
    """
    out = []
    for character in value:
        if character == "\\":
            out.append("\\\\")
        elif character == '"':
            out.append('\\"')
        elif character == "\n":
            out.append("\\n")
        elif character == "\t":
            out.append("\\t")
        elif character == "\r":
            out.append("\\r")
        elif 32 <= ord(character) < 127:
            out.append(character)
        else:
            out.append(f"\\u{{{ord(character):04X}}}")
    return '"' + "".join(out) + '"'


def swift_double(value: float) -> str:
    if value != value:
        return "Double.nan"
    return repr(float(value))


def render() -> str:
    lines: list[str] = []
    add = lines.append

    add("//")
    add("//  GoldenFixtures.swift")
    add("//  IndexTests")
    add("//")
    add("//  GENERATED FILE -- DO NOT EDIT BY HAND.")
    add("//")
    add("//  Produced by scripts/generate_fixtures.py from the Python reference")
    add("//  implementation. Every value below is what index/ returns for the input")
    add("//  beside it; EngineParityTests asserts the Swift engine returns the same.")
    add("//")
    add("//  To regenerate:  python scripts/generate_fixtures.py")
    add("//  To verify:      python scripts/generate_fixtures.py --check")
    add("//")
    add("")
    add("import Foundation")
    add("")
    add("enum GoldenFixtures {")
    add("")

    # -- normalisation ------------------------------------------------------
    add("    /// (input, normalised output)")
    add("    static let normalisation: [(input: String, expected: String)] = [")
    for case in NORMALISATION_CASES:
        add(f"        ({swift_string(case)}, {swift_string(normalize(case).text)}),")
    add("    ]")
    add("")

    # -- offset map ---------------------------------------------------------
    add("    /// (source, needle in normalised space, expected source substring)")
    add("    static let spans: [(source: String, needle: String, expected: String)] = [")
    for source, needle in SPAN_CASES:
        result = normalize(source)
        start = result.text.find(needle)
        if start < 0:
            raise SystemExit(f"span fixture needle {needle!r} not found in {source!r}")
        lo, hi = result.to_source_span(start, start + len(needle))
        add(f"        ({swift_string(source)}, {swift_string(needle)}, "
            f"{swift_string(source[lo:hi])}),")
    add("    ]")
    add("")

    # -- numbers ------------------------------------------------------------
    add("    struct NumberCase {")
    add("        let raw: String")
    add("        let unit: String")
    add("        let defaultScale: String")
    add("        let isValid: Bool")
    add("        let value: Double")
    add("        let isAmbiguous: Bool")
    add("    }")
    add("")
    add("    static let numbers: [NumberCase] = [")
    for raw, unit, scale in NUMBER_CASES:
        # A percent field is parsed with allow_percent=True and unit "units",
        # because the percentage carries its own scale. The recorded `unit`
        # names that convention so the Swift side reproduces it exactly rather
        # than reproducing the value by coincidence.
        allow_percent = unit == "percent"
        parsed = parse_number(
            raw,
            unit="units" if unit == "percent" else unit,
            allow_percent=allow_percent,
            default_scale=scale,
        )
        add("        NumberCase("
            f"raw: {swift_string(raw)}, "
            f"unit: {swift_string(unit)}, "
            f"defaultScale: {swift_string(scale)}, "
            f"isValid: {'true' if parsed.ok else 'false'}, "
            f"value: {swift_double(parsed.value if parsed.ok else 0.0)}, "
            f"isAmbiguous: {'true' if parsed.ambiguous else 'false'}),")
    add("    ]")
    add("")

    # -- dates --------------------------------------------------------------
    add("    struct DateCase {")
    add("        let raw: String")
    add("        let dayFirst: Bool")
    add("        let isValid: Bool")
    add("        let iso: String")
    add("        let isAmbiguous: Bool")
    add("    }")
    add("")
    add("    static let dates: [DateCase] = [")
    for raw, dayfirst in DATE_CASES:
        parsed = parse_date(raw, dayfirst=dayfirst)
        add("        DateCase("
            f"raw: {swift_string(raw)}, "
            f"dayFirst: {'true' if dayfirst else 'false'}, "
            f"isValid: {'true' if parsed.ok else 'false'}, "
            f"iso: {swift_string(parsed.value or '')}, "
            f"isAmbiguous: {'true' if parsed.ambiguous else 'false'}),")
    add("    ]")
    add("")

    # -- sequence similarity ------------------------------------------------
    add("    /// difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()")
    add("    static let similarity: [(a: String, b: String, ratio: Double)] = [")
    for a, b in SIMILARITY_CASES:
        ratio = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
        add(f"        ({swift_string(a)}, {swift_string(b)}, {swift_double(ratio)}),")
    add("    ]")
    add("")

    # -- value support ------------------------------------------------------
    add("    struct SupportCase {")
    add("        let value: String")
    add("        let evidence: String")
    add("        let type: String")
    add("        let unit: String")
    add("        let sourceScale: String")
    add("        let supported: Bool")
    add("        let hasCaveat: Bool")
    add("    }")
    add("")
    add("    static let support: [SupportCase] = [")
    for value, evidence, kwargs in SUPPORT_CASES:
        spec = FieldSpec(name="x", **kwargs)
        parsed = coerce(value, spec)
        supported, reason = supports_value(parsed, evidence, spec)
        add("        SupportCase("
            f"value: {swift_string(value)}, "
            f"evidence: {swift_string(evidence)}, "
            f"type: {swift_string(spec.type)}, "
            f"unit: {swift_string(spec.unit)}, "
            f"sourceScale: {swift_string(spec.source_scale)}, "
            f"supported: {'true' if supported else 'false'}, "
            f"hasCaveat: {'true' if (supported and reason) else 'false'}),")
    add("    ]")
    add("")

    # -- grounding ----------------------------------------------------------
    add("    /// The document the grounding fixtures are matched against.")
    add("    static let groundingDocument: String = " + swift_multiline(GROUNDING_DOCUMENT))
    add("")
    add("    struct GroundingCase {")
    add("        let quote: String")
    add("        let grounded: Bool")
    add("        let method: String")
    add("        let ratio: Double")
    add("        let sourceText: String")
    add("    }")
    add("")
    add("    static let grounding: [GroundingCase] = [")

    document = _FixtureDocument(GROUNDING_DOCUMENT)
    grounder = Grounder(document)
    for quote in GROUNDING_QUOTES:
        result = grounder.ground(quote)
        add("        GroundingCase("
            f"quote: {swift_string(quote)}, "
            f"grounded: {'true' if result.grounded else 'false'}, "
            f"method: {swift_string(_swift_method(result.method))}, "
            f"ratio: {swift_double(result.ratio)}, "
            f"sourceText: {swift_string(result.span.text if result.span else '')}),")
    add("    ]")
    add("")

    # -- BM25 ---------------------------------------------------------------
    add("    /// BM25 parameters, so the two implementations cannot drift apart.")
    add(f"    static let bm25K1: Double = {swift_double(BM25_K1)}")
    add(f"    static let bm25B: Double = {swift_double(BM25_B)}")
    add("")
    add("    static let generatedAt = "
        + swift_string(datetime.now(timezone.utc).strftime("%Y-%m-%d")))
    add("}")
    return "\n".join(lines) + "\n"


def swift_multiline(text: str) -> str:
    """Render a multi-line string as a concatenation of escaped literals."""
    parts = [swift_string(line + "\n") for line in text.split("\n")[:-1]]
    if not parts:
        return '""'
    indented = "\n        + ".join(parts)
    return indented


def _swift_method(method: str) -> str:
    return {"too-short": "tooShort"}.get(method, method)


class _FixtureDocument:
    """The minimum a Grounder needs, without touching the filesystem."""

    def __init__(self, text: str):
        self.text = text
        self.normalized = normalize(text)

    def page_for_offset(self, offset: int) -> int:  # noqa: ARG002
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="exit non-zero if the generated file is out of date")
    args = parser.parse_args()

    rendered = render()

    if args.check:
        if not OUTPUT.is_file():
            print(f"{OUTPUT} does not exist. Run: python scripts/generate_fixtures.py")
            return 1
        current = OUTPUT.read_text(encoding="utf-8")
        # The timestamp line is expected to differ; compare everything else.
        if _without_timestamp(current) != _without_timestamp(rendered):
            print(f"{OUTPUT} is out of date with the Python reference.")
            print("Run: python scripts/generate_fixtures.py")
            return 1
        print(f"{OUTPUT.name} is up to date.")
        return 0

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(rendered, encoding="utf-8")
    counts = {
        "normalisation": len(NORMALISATION_CASES),
        "spans": len(SPAN_CASES),
        "numbers": len(NUMBER_CASES),
        "dates": len(DATE_CASES),
        "similarity": len(SIMILARITY_CASES),
        "support": len(SUPPORT_CASES),
        "grounding": len(GROUNDING_QUOTES),
    }
    total = sum(counts.values())
    print(f"wrote {OUTPUT} ({total} fixtures)")
    for name, count in counts.items():
        print(f"  {count:3d}  {name}")
    return 0


def _without_timestamp(text: str) -> str:
    return "\n".join(
        line for line in text.split("\n") if "generatedAt" not in line
    )


if __name__ == "__main__":
    raise SystemExit(main())
