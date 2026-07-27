"""Choosing which parts of a document to show the model.

A 200-page prospectus does not fit in a context window, and stuffing in as much
as fits is not a neutral choice: it silently biases extraction towards whatever
happens to appear early in the file. Index instead scores every segment against
the schema's own vocabulary and sends the best ones, in document order, up to
an explicit character budget.

Scoring is lexical (BM25) rather than embedding-based, for three reasons that
matter more here than raw retrieval quality:

* it runs offline, so a replication package does not depend on an embedding
  endpoint still existing;
* it is deterministic to the last decimal, so the same corpus yields the same
  prompts on any machine;
* it is inspectable -- ``index explain`` can show exactly why a segment was
  selected, which an opaque vector similarity cannot.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .document import Document, Segment
from .schema import FieldSpec

__all__ = ["SegmentRanker", "select_segments", "ScoredSegment"]

_WORD = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    """
    a an and are as at be by for from has have if in into is it its of on or that
    the their there this to was were which with will would shall may
    il lo la i gli le di del della dei delle e ed un una che per con non
    """.split()
)

# BM25 parameters. k1 controls term-frequency saturation, b the length
# normalisation. The defaults are the standard ones and are exposed so a
# replication can record them.
BM25_K1 = 1.2
BM25_B = 0.75


@dataclass(frozen=True)
class ScoredSegment:
    segment: Segment
    score: float
    matched: Tuple[str, ...]

    def as_dict(self) -> dict:
        return {
            "segment_id": self.segment.id,
            "page": self.segment.page,
            "score": round(self.score, 4),
            "matched_terms": list(self.matched),
        }


def _tokenize(text: str) -> List[str]:
    return [t for t in _WORD.findall(text.lower()) if t not in _STOPWORDS and len(t) > 1]


class SegmentRanker:
    """BM25 index over one document's segments."""

    def __init__(self, document: Document, *, k1: float = BM25_K1, b: float = BM25_B):
        self.document = document
        self.k1 = k1
        self.b = b
        self._tokens: List[List[str]] = [_tokenize(s.text) for s in document.segments]
        self._tf: List[Counter] = [Counter(toks) for toks in self._tokens]
        self._lengths = [len(toks) for toks in self._tokens]
        self._avg_len = (sum(self._lengths) / len(self._lengths)) if self._lengths else 1.0
        self._df: Counter = Counter()
        for toks in self._tokens:
            self._df.update(set(toks))
        self._n = max(len(document.segments), 1)

    def _idf(self, term: str) -> float:
        """Inverse document frequency, in the variant Lucene uses.

        The ``1 +`` inside the logarithm is what distinguishes this from the
        textbook BM25 idf. Without it, a term occurring in more than half the
        segments gets a negative weight, so a document that mentions a common
        term more often is ranked *below* one that does not -- an effect that
        is invisible on a large corpus and severe here, where the collection is
        the handful of segments of a single document. With it, a ubiquitous
        term simply carries little weight instead of harmful weight.
        """
        df = self._df.get(term, 0)
        return max(0.0, math.log(1.0 + (self._n - df + 0.5) / (df + 0.5)))

    def score_query(self, terms: Sequence[str]) -> List[ScoredSegment]:
        """Score every segment against ``terms``, best first."""
        results: List[ScoredSegment] = []
        for i, segment in enumerate(self.document.segments):
            tf = self._tf[i]
            length = self._lengths[i] or 1
            score = 0.0
            matched: List[str] = []
            for term in terms:
                freq = tf.get(term, 0)
                if not freq:
                    continue
                matched.append(term)
                idf = self._idf(term)
                denominator = freq + self.k1 * (
                    1 - self.b + self.b * length / (self._avg_len or 1.0)
                )
                score += idf * (freq * (self.k1 + 1)) / denominator
            if score > 0:
                results.append(
                    ScoredSegment(segment, score, tuple(sorted(set(matched))))
                )
        # Ties broken by document order so the ranking is total and stable.
        results.sort(key=lambda r: (-r.score, r.segment.char_start))
        return results


def field_terms(field: FieldSpec) -> List[str]:
    """Query vocabulary for one field.

    Drawn from the field name, its description, its guidance and its enum
    labels -- i.e. from the researcher's own words. There is no hidden term
    expansion: what you write in the schema is what is searched for, which
    means a field that retrieves badly is fixed by editing the schema.
    """
    text = " ".join(
        [field.name.replace("_", " "), field.description, field.guidance]
        + list(field.choices)
    )
    seen: List[str] = []
    for token in _tokenize(text):
        if token not in seen:
            seen.append(token)
    return seen


def select_segments(
    document: Document,
    fields: Sequence[FieldSpec],
    *,
    max_chars: int = 24_000,
    min_segments: int = 3,
    always_include_first_page: bool = True,
) -> Tuple[List[Segment], List[ScoredSegment]]:
    """Pick the segments to send to the model.

    Args:
        document: the parsed source.
        fields: the fields being extracted in this call.
        max_chars: character budget for the excerpt. Roughly four characters
            per token, so 24k characters is about 6k tokens of document.
        min_segments: floor, so a short but low-scoring document still gets
            sent rather than producing a vacuous "not found" for everything.
        always_include_first_page: cover pages carry the entity name, the
            reporting date and the currency and scale conventions, which are
            what most schemas need and what BM25 is worst at finding.

    Returns:
        ``(selected, ranking)`` -- the chosen segments in document order, and
        the full scored ranking for ``index explain``.
    """
    if not document.segments:
        return [], []

    if len(document.text) <= max_chars:
        return list(document.segments), []

    ranker = SegmentRanker(document)
    terms: List[str] = []
    for field in fields:
        for term in field_terms(field):
            if term not in terms:
                terms.append(term)

    ranking = ranker.score_query(terms) if terms else []

    chosen: Dict[str, Segment] = {}
    budget = max_chars

    if always_include_first_page:
        for segment in document.segments_for_page(1):
            if len(segment.text) <= budget:
                chosen[segment.id] = segment
                budget -= len(segment.text)

    for scored in ranking:
        if scored.segment.id in chosen:
            continue
        if len(scored.segment.text) > budget:
            continue
        chosen[scored.segment.id] = scored.segment
        budget -= len(scored.segment.text)

    if len(chosen) < min_segments:
        for segment in document.segments:
            if segment.id not in chosen:
                chosen[segment.id] = segment
            if len(chosen) >= min_segments:
                break

    ordered = sorted(chosen.values(), key=lambda s: s.char_start)
    return ordered, ranking
