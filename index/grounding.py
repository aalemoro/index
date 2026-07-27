"""Verifying that an extracted value is actually supported by the source.

This is the part of Index that makes its output usable in research. A language
model asked to read a filing will happily return a well-formed, plausible,
entirely invented number. Index therefore never accepts a bare value: the model
must also return the passage it read the value from, and that passage is then
searched for in the source document.

Three outcomes are possible for every extracted field:

``grounded``
    The quote was located in the document. The value carries an exact character
    span and page number, and can be cited.
``ungrounded``
    The quote could not be located above the similarity threshold. The value is
    still reported but flagged, and is excluded from the dataset by default.
``unsupported value``
    The quote *was* located, but the value the model reported cannot be derived
    from it -- it quoted the right sentence and misread the figure. See
    :mod:`index.values`.

Only the first outcome is counted as an extraction. The other two are surfaced
for review rather than silently dropped, because their rate is itself a
diagnostic: a schema whose fields are mostly ungrounded is a badly specified
schema, not a bad model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Sequence, Tuple

from .document import Document
from .textnorm import normalize_quote

__all__ = ["Span", "GroundingResult", "Grounder", "DEFAULT_MIN_RATIO"]

# Similarity below which a quote is treated as not found. Chosen so that a
# model paraphrasing or re-punctuating a passage still matches, while a quote
# it invented does not. See docs/METHODOLOGY.md for the calibration.
DEFAULT_MIN_RATIO = 0.82

# Quotes shorter than this are too weak to ground: almost any document contains
# "the Company" somewhere, so matching it proves nothing.
MIN_QUOTE_CHARS = 12

_TOKEN = re.compile(r"[a-z0-9]+")
_ANCHOR_N = 3  # word n-gram length used to seed the fuzzy search


@dataclass(frozen=True)
class Span:
    """An exact, citable location in a source document."""

    char_start: int
    char_end: int
    page: int
    text: str  # the source text as it actually appears, not the model's quote

    def as_dict(self) -> dict:
        return {
            "char_start": self.char_start,
            "char_end": self.char_end,
            "page": self.page,
            "text": self.text,
        }

    def cite(self, doc_name: str) -> str:
        """Human-readable citation, e.g. ``report.pdf p.14 [2201-2288]``."""
        return f"{doc_name} p.{self.page} [{self.char_start}-{self.char_end}]"


@dataclass(frozen=True)
class GroundingResult:
    """Outcome of trying to locate one quote in one document."""

    grounded: bool
    method: str  # "exact" | "fuzzy" | "none" | "too-short"
    ratio: float
    span: Optional[Span] = None
    occurrences: int = 0
    note: str = ""

    @property
    def ambiguous(self) -> bool:
        """True when the quote matched in more than one place.

        Not an error, but it weakens the citation: the reported span is the
        first occurrence and may not be the one the model actually read.
        """
        return self.occurrences > 1

    def as_dict(self) -> dict:
        return {
            "grounded": self.grounded,
            "method": self.method,
            "ratio": round(self.ratio, 4),
            "occurrences": self.occurrences,
            "ambiguous": self.ambiguous,
            "note": self.note,
            "span": self.span.as_dict() if self.span else None,
        }


class Grounder:
    """Locates quotes within one document.

    Builds a word n-gram position index once, then answers each grounding query
    in time proportional to the number of anchor hits rather than to the length
    of the document. Construct one per document and reuse it across fields.
    """

    def __init__(self, document: Document, *, min_ratio: float = DEFAULT_MIN_RATIO):
        self.document = document
        self.min_ratio = min_ratio
        self._norm = document.normalized
        self._anchors: Dict[str, List[int]] = {}
        self._token_positions: List[Tuple[int, str]] = []
        self._build_index()

    # -- index ---------------------------------------------------------------

    def _build_index(self) -> None:
        text = self._norm.text
        tokens = [(m.start(), m.group()) for m in _TOKEN.finditer(text)]
        self._token_positions = tokens
        for i in range(len(tokens) - _ANCHOR_N + 1):
            key = " ".join(tok for _, tok in tokens[i : i + _ANCHOR_N])
            self._anchors.setdefault(key, []).append(tokens[i][0])

    # -- public API ----------------------------------------------------------

    def ground(
        self,
        quote: str,
        *,
        hint_span: Optional[Tuple[int, int]] = None,
    ) -> GroundingResult:
        """Locate ``quote`` in the document.

        Args:
            quote: the passage the model claims to have read.
            hint_span: an optional source-space span (typically the retrieval
                segment the model was shown). When the quote occurs several
                times, the occurrence inside the hint is preferred, which
                removes most ambiguity in documents with repeated boilerplate.
        """
        if not quote or not quote.strip():
            return GroundingResult(False, "none", 0.0, note="empty quote")

        needle = normalize_quote(quote)
        if len(needle) < MIN_QUOTE_CHARS:
            return GroundingResult(
                False,
                "too-short",
                0.0,
                note=f"quote shorter than {MIN_QUOTE_CHARS} characters; "
                f"too weak to establish provenance",
            )

        exact = self._find_exact(needle, hint_span)
        if exact is not None:
            span, count = exact
            return GroundingResult(True, "exact", 1.0, span=span, occurrences=count)

        fuzzy = self._find_fuzzy(needle)
        if fuzzy is None:
            return GroundingResult(
                False, "none", 0.0, note="quote not found in source document"
            )
        span, ratio = fuzzy
        if ratio < self.min_ratio:
            return GroundingResult(
                False,
                "none",
                ratio,
                note=f"best match {ratio:.3f} below threshold {self.min_ratio:.2f}",
            )
        return GroundingResult(True, "fuzzy", ratio, span=span, occurrences=1)

    # -- search strategies ---------------------------------------------------

    def _find_exact(
        self, needle: str, hint_span: Optional[Tuple[int, int]]
    ) -> Optional[Tuple[Span, int]]:
        text = self._norm.text
        positions: List[int] = []
        start = text.find(needle)
        while start != -1:
            positions.append(start)
            if len(positions) >= 64:  # boilerplate; no point counting further
                break
            start = text.find(needle, start + 1)

        if not positions:
            return None

        chosen = positions[0]
        if hint_span is not None:
            lo, hi = hint_span
            for pos in positions:
                src_start, _ = self._norm.to_source_span(pos, pos + len(needle))
                if lo <= src_start < hi:
                    chosen = pos
                    break

        return self._make_span(chosen, chosen + len(needle)), len(positions)

    def _find_fuzzy(self, needle: str) -> Optional[Tuple[Span, float]]:
        """Anchor-seeded fuzzy search.

        Rather than sliding a window across the whole document, the quote's own
        word trigrams are looked up in the position index. Each hit defines a
        candidate window, which is scored with ``SequenceMatcher``. Candidates
        are evaluated in document order and ties broken by earliest position,
        so the result is deterministic.
        """
        tokens = [(m.start(), m.group()) for m in _TOKEN.finditer(needle)]
        if len(tokens) < _ANCHOR_N:
            return None

        # Each anchor records where it sits *inside the quote*, so a hit in the
        # document can be turned into a window aligned to the quote rather than
        # merely centred on the anchor. Without that offset an anchor near the
        # end of a long quote produces a window missing the quote's beginning,
        # and the resulting similarity is far too low.
        keys = [
            (
                " ".join(token for _, token in tokens[i : i + _ANCHOR_N]),
                tokens[i][0],
            )
            for i in range(len(tokens) - _ANCHOR_N + 1)
        ]
        # Prefer rare anchors: they point at fewer, better candidate windows.
        keys.sort(key=lambda item: (len(self._anchors.get(item[0], ())) or 1 << 30, item[0]))

        span_len = len(needle)
        pad = max(24, span_len // 5)
        candidates: List[int] = []
        seen: set[int] = set()
        bucket_size = max(32, span_len // 3)

        for key, key_offset in keys[:24]:
            for pos in self._anchors.get(key, ())[:16]:
                start = pos - key_offset
                bucket = start // bucket_size
                if bucket in seen:
                    continue
                seen.add(bucket)
                candidates.append(start)
            if len(candidates) >= 64:
                break

        if not candidates:
            return None

        text = self._norm.text
        best_ratio = 0.0
        best_bounds: Optional[Tuple[int, int]] = None

        for start in sorted(candidates):
            lo = max(0, start - pad)
            hi = min(len(text), start + span_len + pad)
            window = text[lo:hi]

            rough = SequenceMatcher(None, window, needle, autojunk=False)
            if rough.real_quick_ratio() < 0.3:
                continue

            start, end = self._tighten(rough, window, lo, span_len)
            tightened = text[start:end]
            if not tightened:
                continue
            ratio = SequenceMatcher(None, tightened, needle, autojunk=False).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_bounds = (start, end)

        if best_bounds is None:
            return None
        return self._make_span(*best_bounds), best_ratio

    @staticmethod
    def _tighten(
        matcher: SequenceMatcher, window: str, offset: int, needle_len: int
    ) -> Tuple[int, int]:
        """Trim a padded window down to the region that actually matched.

        Spanning from the first matching block to the last is wrong in the
        common case: a short incidental block ("the", " of ") somewhere else in
        the window drags the span out to several times the length of the quote,
        and the resulting similarity understates the match badly enough to
        reject a good one.

        Instead the longest block anchors the span, which is then grown over
        adjacent blocks only while the gap between them stays small relative to
        the quote. That keeps a genuine match with a couple of inserted words
        intact while refusing to bridge unrelated text.
        """
        blocks = [b for b in matcher.get_matching_blocks() if b.size > 0]
        if not blocks:
            return (offset, offset + len(window))

        anchor = max(range(len(blocks)), key=lambda i: blocks[i].size)
        max_gap = max(20, int(needle_len * 0.35))

        first = anchor
        while first > 0:
            previous = blocks[first - 1]
            if blocks[first].a - (previous.a + previous.size) > max_gap:
                break
            first -= 1

        last = anchor
        while last < len(blocks) - 1:
            following = blocks[last + 1]
            if following.a - (blocks[last].a + blocks[last].size) > max_gap:
                break
            last += 1

        return (offset + blocks[first].a, offset + blocks[last].a + blocks[last].size)

    def _make_span(self, norm_start: int, norm_end: int) -> Span:
        src_start, src_end = self._norm.to_source_span(norm_start, norm_end)
        return Span(
            char_start=src_start,
            char_end=src_end,
            page=self.document.page_for_offset(src_start),
            text=self.document.text[src_start:src_end],
        )


def ground_all(
    document: Document,
    quotes: Sequence[str],
    *,
    min_ratio: float = DEFAULT_MIN_RATIO,
) -> List[GroundingResult]:
    """Convenience helper: ground several quotes against one document."""
    grounder = Grounder(document, min_ratio=min_ratio)
    return [grounder.ground(q) for q in quotes]
