"""Typed parsing of extracted values, and checking them against their evidence.

Grounding proves the model quoted a real passage. It does not prove the model
read that passage correctly: quoting "total net revenue of EUR 1,284.6 million"
and then reporting ``1284.6`` is right, reporting ``1248.6`` is a transposition
the quote itself refutes. This module closes that gap by re-deriving the value
from the evidence text and comparing.

It also does the boring but load-bearing work of turning what a document says
into what a dataset needs: ``(1,284)`` into ``-1284``, ``1.284,6`` into
``1284.6``, ``EUR 1.2bn`` into ``1200`` millions, ``31 December 2024`` into
``2024-12-31``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, List, Optional, Sequence, Tuple

__all__ = [
    "ParsedValue",
    "parse_number",
    "parse_date",
    "parse_boolean",
    "coerce",
    "numbers_in",
    "supports_value",
    "SCALE_WORDS",
]

# Multipliers applied to a figure when the document states a scale in words.
SCALE_WORDS = {
    "hundred": 1e2,
    "thousand": 1e3,
    "k": 1e3,
    "million": 1e6,
    "millions": 1e6,
    "mln": 1e6,
    "mn": 1e6,
    "m": 1e6,
    "milione": 1e6,
    "milioni": 1e6,
    "billion": 1e9,
    "billions": 1e9,
    "bn": 1e9,
    "bln": 1e9,
    "b": 1e9,
    "miliardo": 1e9,
    "miliardi": 1e9,
    "trillion": 1e12,
    "tn": 1e12,
    "crore": 1e7,
    "lakh": 1e5,
}

# Named units a schema field can request its output in.
UNIT_FACTORS = {
    "units": 1.0,
    "ones": 1.0,
    "thousands": 1e3,
    "millions": 1e6,
    "billions": 1e9,
    "percent": 1.0,
}

_CURRENCY = r"(?:[$€£¥₹]|\b(?:usd|eur|gbp|jpy|chf|cny|inr|cad|aud|sek|nok|dkk)\b)"

# Scale words, longest alternative first so that "million" is never matched as
# the shorter "m". Each word alternative is anchored with a word boundary; the
# bare "%" is not, because it is punctuation rather than a word.
_SCALE_ALT = (
    r"percent|per\ cent|bps|basis\ points|hundreds?|thousands?|"
    r"millions?|milioni?|miliardi?|billions?|trillions?|"
    r"mln|mn|bln|bn|tn|crore|lakh|k|m|b"
)

# A number, optionally parenthesised (accounting negative), optionally signed,
# with either grouping convention, optionally followed by a scale word or %.
_NUMBER_RE = re.compile(
    r"""
    (?P<paren>\()?                            # accounting negative
    \s*(?P<cur_pre>""" + _CURRENCY + r""")?\s*
    (?P<sign>[-+−])?\s*
    (?P<digits>
        \d{1,3}(?:[.,][\  ]?\d{3})+(?:[.,]\d+)?   # grouped: 1,234,567.89
      | \d{1,3}(?:[\  ]\d{3})+(?:[.,]\d+)?        # space-grouped: 1 234 567
      | \d+(?:[.,]\d+)?                              # plain:   1234.89
    )
    (?:\s*(?P<scale>%|(?:""" + _SCALE_ALT + r""")\b))?
    \s*(?P<cur_post>""" + _CURRENCY + r""")?
    (?(paren)\s*\))                           # close paren only if one opened
    """,
    re.IGNORECASE | re.VERBOSE,
)

_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_NUM_DATE = re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})\b")
_MONTHS = {
    "january": 1, "jan": 1, "gennaio": 1, "enero": 1, "janvier": 1,
    "february": 2, "feb": 2, "febbraio": 2, "febrero": 2, "fevrier": 2,
    "march": 3, "mar": 3, "marzo": 3, "mars": 3,
    "april": 4, "apr": 4, "aprile": 4, "abril": 4, "avril": 4,
    "may": 5, "maggio": 5, "mayo": 5, "mai": 5,
    "june": 6, "jun": 6, "giugno": 6, "junio": 6, "juin": 6,
    "july": 7, "jul": 7, "luglio": 7, "julio": 7, "juillet": 7,
    "august": 8, "aug": 8, "agosto": 8, "aout": 8,
    "september": 9, "sep": 9, "sept": 9, "settembre": 9, "septiembre": 9, "septembre": 9,
    "october": 10, "oct": 10, "ottobre": 10, "octubre": 10, "octobre": 10,
    "november": 11, "nov": 11, "novembre": 11, "noviembre": 11,
    "december": 12, "dec": 12, "dicembre": 12, "diciembre": 12, "decembre": 12,
}
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
_TEXT_DATE_DMY = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_ALT})\.?,?\s+(\d{{4}})\b",
    re.IGNORECASE,
)
_TEXT_DATE_MDY = re.compile(
    rf"\b({_MONTH_ALT})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b",
    re.IGNORECASE,
)

_TRUE_WORDS = {"true", "yes", "y", "1", "si", "sì", "vero", "affirmative", "present"}
_FALSE_WORDS = {"false", "no", "n", "0", "falso", "negative", "absent", "none"}


@dataclass(frozen=True)
class ParsedValue:
    """A raw model output turned into a typed value."""

    value: Any
    raw: str
    ok: bool
    error: str = ""
    ambiguous: bool = False
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "value": self.value,
            "raw": self.raw,
            "ok": self.ok,
            "error": self.error,
            "ambiguous": self.ambiguous,
            "note": self.note,
        }


# -- number parsing ----------------------------------------------------------


def _strip_grouping(digits: str) -> Tuple[Optional[float], bool]:
    """Interpret a digit string under either grouping convention.

    Returns ``(value, ambiguous)``. Ambiguity arises only for strings like
    ``1,234`` which is 1234 under US convention and 1.234 under European; that
    case is resolved as 1234 (grouping) because a three-digit group after a
    single separator is overwhelmingly grouping in financial documents, and the
    ambiguity is flagged so a reviewer can see it.
    """
    s = digits.replace(" ", "").replace(" ", "")
    commas = s.count(",")
    dots = s.count(".")

    if commas and dots:
        # Whichever appears last is the decimal separator.
        decimal = "," if s.rfind(",") > s.rfind(".") else "."
        group = "." if decimal == "," else ","
        s = s.replace(group, "").replace(decimal, ".")
        return _to_float(s), False

    if commas or dots:
        sep = "," if commas else "."
        count = commas or dots
        parts = s.split(sep)
        tail = parts[-1]
        if count > 1:
            # Repeated separator can only be grouping: 1.234.567
            return _to_float(s.replace(sep, "")), False
        if len(tail) == 3 and len(parts[0]) <= 3:
            # Exactly one separator with a 3-digit tail: genuinely ambiguous.
            return _to_float(s.replace(sep, "")), True
        return _to_float(s.replace(sep, ".") if sep == "," else s), False

    return _to_float(s), False


def _to_float(s: str) -> Optional[float]:
    try:
        return float(s)
    except ValueError:
        return None


def _scale_factor(scale: Optional[str]) -> Tuple[float, bool]:
    """Multiplier for a trailing scale word. Second element flags a percentage."""
    if not scale:
        return 1.0, False
    key = scale.strip().lower().replace("\xa0", " ")
    if key in {"%", "percent", "per cent"}:
        return 1.0, True
    if key in {"bps", "basis points"}:
        return 0.01, True
    return SCALE_WORDS.get(key, 1.0), False


def parse_number(
    raw: str,
    *,
    unit: str = "units",
    allow_percent: bool = True,
    default_scale: str = "",
) -> ParsedValue:
    """Parse a single number out of ``raw``.

    Args:
        raw: text such as ``"EUR (1,284.6) million"``.
        unit: the unit the schema wants the result in. ``"millions"`` means a
            document saying ``1.2 billion`` yields ``1200.0``.
        allow_percent: when False, a trailing ``%`` is an error rather than a
            unit, which catches a model returning a margin where a level was
            asked for.
        default_scale: the scale to assume when the figure carries no scale
            word of its own. Financial statements routinely state their scale
            once, in a column header ("in thousands of pounds"), and never
            again; a field can declare that convention with ``source_scale``
            in the schema. An inline scale word always wins, so a corpus mixing
            both conventions is still read correctly.
    """
    if raw is None:
        return ParsedValue(None, "", False, "no value")
    text = str(raw).strip()
    if not text:
        return ParsedValue(None, text, False, "empty value")

    match = _NUMBER_RE.search(text)
    if not match:
        return ParsedValue(None, text, False, "no number found in value")

    number, ambiguous = _strip_grouping(match.group("digits"))
    if number is None:
        return ParsedValue(None, text, False, f"unparseable number {match.group('digits')!r}")

    factor, is_percent = _scale_factor(match.group("scale"))
    if is_percent and not allow_percent:
        return ParsedValue(None, text, False, "percentage supplied where a level was expected")

    inferred = False
    if not is_percent and match.group("scale") is None and default_scale:
        factor = UNIT_FACTORS.get(default_scale.lower(), 1.0)
        inferred = factor != 1.0

    number *= factor
    if match.group("sign") in {"-", "−"} or match.group("paren"):
        number = -number

    if not is_percent:
        target = UNIT_FACTORS.get(unit.lower())
        if target is None:
            return ParsedValue(None, text, False, f"unknown unit {unit!r}")
        number /= target

    notes = []
    if ambiguous:
        notes.append("thousands separator ambiguous (read as grouping)")
    if inferred:
        notes.append(f"no inline scale word; read as {default_scale} per the schema")
    return ParsedValue(
        value=number,
        raw=text,
        ok=True,
        ambiguous=ambiguous,
        note="; ".join(notes),
    )


def numbers_in(
    text: str, *, unit: str = "units", default_scale: str = ""
) -> List[Tuple[float, bool]]:
    """Every number appearing in ``text``, expressed in ``unit``.

    Returns ``(value, inline)`` pairs, where ``inline`` is True when the
    reading came from a scale word printed next to the figure and False when it
    rests on the ``source_scale`` the schema declares.

    The distinction matters. A value that matches an inline reading is
    supported by the passage itself. A value that only matches a declared-scale
    reading is supported by the passage *plus* a convention the researcher
    asserted, and the caller flags it.

    Only two readings are offered for a bare figure: the figure as printed, and
    the figure under the declared ``source_scale``. Earlier versions also tried
    every conventional scale, which made the check useless in exactly the case
    it exists for -- with x1, x1e3, x1e6 and x1e9 all admissible, a value a
    thousand times too large matches something and passes.
    """
    out: List[Tuple[float, bool]] = []
    target = UNIT_FACTORS.get(unit.lower(), 1.0)
    declared = UNIT_FACTORS.get(default_scale.lower()) if default_scale else None

    for match in _NUMBER_RE.finditer(text):
        base, _ = _strip_grouping(match.group("digits"))
        if base is None:
            continue
        negative = match.group("sign") in {"-", "\u2212"} or bool(match.group("paren"))
        scale_word = match.group("scale")
        factor, is_percent = _scale_factor(scale_word)
        signed = -base if negative else base

        if is_percent:
            # A percentage is not a candidate reading for a level field; the
            # caller filters on type, but offering it here would let "an
            # increase of 5,0 per cent" support a reported value of 5.
            if unit.lower() == "percent":
                out.append((signed * factor, True))
            continue

        if scale_word is not None:
            out.append((signed * factor / target, True))
            continue

        # A bare figure gets exactly one reading, and it is the same one
        # ``parse_number`` would give it: the schema's declared scale when
        # there is one, otherwise face value. Offering both would readmit the
        # factor-of-a-thousand error this check exists to catch, since the
        # face-value reading of a figure printed in thousands coincides with a
        # thousandfold-wrong answer.
        scale = declared if declared is not None else 1.0
        out.append((signed * scale / target, False))

    return out


# -- date parsing ------------------------------------------------------------


def parse_date(raw: str, *, dayfirst: bool = True) -> ParsedValue:
    """Parse a date into an ISO ``YYYY-MM-DD`` string.

    Args:
        dayfirst: how to read a purely numeric date whose first two components
            are both <= 12. European documents are day-first, US filings are
            not; the schema declares which, and genuinely ambiguous dates are
            flagged either way.
    """
    if raw is None:
        return ParsedValue(None, "", False, "no value")
    text = str(raw).strip()
    if not text:
        return ParsedValue(None, text, False, "empty value")

    iso = _ISO_DATE.search(text)
    if iso:
        return _build_date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)), text)

    dmy = _TEXT_DATE_DMY.search(text)
    if dmy:
        return _build_date(
            int(dmy.group(3)), _MONTHS[dmy.group(2).lower()], int(dmy.group(1)), text
        )

    mdy = _TEXT_DATE_MDY.search(text)
    if mdy:
        return _build_date(
            int(mdy.group(3)), _MONTHS[mdy.group(1).lower()], int(mdy.group(2)), text
        )

    num = _NUM_DATE.search(text)
    if num:
        a, b, year = int(num.group(1)), int(num.group(2)), int(num.group(3))
        if year < 100:
            year += 2000 if year < 70 else 1900
        ambiguous = a <= 12 and b <= 12 and a != b
        if a > 12:
            day, month = a, b
        elif b > 12:
            day, month = b, a
        else:
            day, month = (a, b) if dayfirst else (b, a)
        result = _build_date(year, month, day, text)
        if result.ok and ambiguous:
            return ParsedValue(
                result.value,
                text,
                True,
                ambiguous=True,
                note=f"numeric date ambiguous; read as {'day-first' if dayfirst else 'month-first'}",
            )
        return result

    return ParsedValue(None, text, False, "no recognisable date")


def _build_date(year: int, month: int, day: int, raw: str) -> ParsedValue:
    try:
        return ParsedValue(date(year, month, day).isoformat(), raw, True)
    except ValueError as exc:
        return ParsedValue(None, raw, False, f"invalid date: {exc}")


# -- other scalars -----------------------------------------------------------


def parse_boolean(raw: str) -> ParsedValue:
    text = str(raw).strip().lower()
    if text in _TRUE_WORDS:
        return ParsedValue(True, str(raw), True)
    if text in _FALSE_WORDS:
        return ParsedValue(False, str(raw), True)
    return ParsedValue(None, str(raw), False, f"not a boolean: {raw!r}")


def parse_enum(raw: str, choices: Sequence[str]) -> ParsedValue:
    text = str(raw).strip()
    lowered = text.lower()
    for choice in choices:
        if lowered == choice.lower():
            return ParsedValue(choice, text, True)
    # Accept an unambiguous prefix, which is how models usually miss.
    hits = [c for c in choices if c.lower().startswith(lowered) and lowered]
    if len(hits) == 1:
        return ParsedValue(hits[0], text, True, note=f"matched {hits[0]!r} by prefix")
    return ParsedValue(
        None, text, False, f"{text!r} is not one of {list(choices)}"
    )


def coerce(raw: Any, field) -> ParsedValue:
    """Parse ``raw`` according to a schema field's declared type."""
    kind = field.type
    if raw is None:
        return ParsedValue(None, "", False, "no value")
    if kind == "string":
        text = str(raw).strip()
        return ParsedValue(text, text, bool(text), "" if text else "empty string")
    if kind in {"number", "currency"}:
        return parse_number(
            raw, unit=field.unit, allow_percent=False, default_scale=field.source_scale
        )
    if kind == "percent":
        return parse_number(raw, unit="percent")
    if kind == "integer":
        parsed = parse_number(
            raw, unit=field.unit, allow_percent=False, default_scale=field.source_scale
        )
        if not parsed.ok:
            return parsed
        if abs(parsed.value - round(parsed.value)) > 1e-9:
            return ParsedValue(None, parsed.raw, False, "expected an integer")
        return ParsedValue(int(round(parsed.value)), parsed.raw, True,
                           ambiguous=parsed.ambiguous, note=parsed.note)
    if kind == "date":
        return parse_date(raw, dayfirst=field.dayfirst)
    if kind == "boolean":
        return parse_boolean(raw)
    if kind == "enum":
        return parse_enum(raw, field.choices)
    return ParsedValue(None, str(raw), False, f"unknown field type {kind!r}")


# -- evidence consistency ----------------------------------------------------


def supports_value(parsed: ParsedValue, evidence: str, field) -> Tuple[bool, str]:
    """Does ``evidence`` actually support ``parsed``?

    Returns ``(supported, reason)``. A ``False`` here is the interesting case:
    the quote was found in the document, so the model was reading real text,
    but the value it reported is not in that text. In practice this catches
    digit transposition, picking the prior-year column, and sign errors on
    parenthesised negatives.

    String and enum fields are checked loosely (the value should appear in, or
    be implied by, the passage); numeric and date fields are checked exactly.
    """
    if not parsed.ok or parsed.value is None:
        return False, "value did not parse"
    if not evidence.strip():
        return False, "no evidence text"

    kind = field.type

    if kind in {"number", "currency", "integer", "percent"}:
        unit = "percent" if kind == "percent" else field.unit
        candidates = numbers_in(
            evidence, unit=unit, default_scale=field.source_scale
        )
        if not candidates:
            return False, "evidence contains no numbers"
        target = float(parsed.value)
        tolerance = max(abs(target) * field.rel_tolerance, field.abs_tolerance)

        matches = [(v, inline) for v, inline in candidates if abs(v - target) <= tolerance]
        if any(inline for _, inline in matches):
            return True, ""
        if matches:
            if not field.source_scale:
                # The figure is printed with no scale word and the schema
                # declares no convention, so it was read at face value. That is
                # the ordinary case and needs no caveat.
                return True, ""
            return True, (
                f"supported under the schema's declared source_scale "
                f"({field.source_scale}): the passage prints the figure without "
                f"a scale word, so this reading rests on that convention rather "
                f"than on the passage alone"
            )
        near = min(candidates, key=lambda item: abs(item[0] - target))[0]
        return (
            False,
            f"reported {target:g} but evidence contains {near:g} "
            f"(closest of {len(candidates)} readings)",
        )

    if kind == "date":
        for parser in (parse_date,):
            found = parser(evidence, dayfirst=field.dayfirst)
            if found.ok and found.value == parsed.value:
                return True, ""
        # Scan the whole passage, not just its first date.
        for match in _iter_dates(evidence, field.dayfirst):
            if match == parsed.value:
                return True, ""
        return False, f"date {parsed.value} does not appear in the evidence"

    if kind == "boolean":
        # A boolean is a judgement about the passage, not a literal in it.
        return True, ""

    text = str(parsed.value).strip().lower()
    if not text:
        return False, "empty value"
    haystack = " ".join(evidence.lower().split())
    if text in haystack:
        return True, ""
    if kind == "enum":
        # Enum labels are the analyst's vocabulary, not the document's.
        return True, ""
    tokens = [t for t in re.findall(r"[a-z0-9]+", text) if len(t) > 2]
    if tokens and sum(t in haystack for t in tokens) / len(tokens) >= 0.7:
        return True, ""
    return False, "value does not appear in the evidence passage"


def _iter_dates(text: str, dayfirst: bool) -> List[str]:
    out: List[str] = []
    for regex, order in (
        (_ISO_DATE, "iso"),
        (_TEXT_DATE_DMY, "dmy"),
        (_TEXT_DATE_MDY, "mdy"),
        (_NUM_DATE, "num"),
    ):
        for match in regex.finditer(text):
            parsed = parse_date(match.group(0), dayfirst=dayfirst)
            if parsed.ok:
                out.append(parsed.value)
    return out
