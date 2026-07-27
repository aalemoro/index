"""Deterministic text normalisation with a character-level offset map.

Grounding an extracted value means proving that the model's evidence quote
really occurs in the source document. That comparison cannot be done on raw
PDF text: extractors emit soft hyphens, ligatures, non-breaking spaces, curly
quotes and line-wrap hyphenation, none of which a language model reproduces
faithfully when it quotes a passage.

This module builds a *normalised* view of a document together with a map from
every normalised character back to its offset in the original text, so a match
found in normalised space can always be reported as an exact span of the
original document. The transformation is pure and deterministic: the same input
always yields byte-identical output, which is what makes the resulting spans
citable in a paper.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Dict, List, Tuple

__all__ = ["NormalizedText", "normalize", "normalize_quote"]


# Characters that PDF producers emit but that models never reproduce verbatim.
# Mapped to their plain ASCII equivalent before comparison.
_CHAR_FOLD: Dict[str, str] = {
    " ": " ",  # no-break space
    " ": " ",  # figure space
    " ": " ",  # thin space
    " ": " ",  # hair space
    " ": " ",  # narrow no-break space
    "　": " ",  # ideographic space
    "‐": "-",  # hyphen
    "‑": "-",  # non-breaking hyphen
    "‒": "-",  # figure dash
    "–": "-",  # en dash
    "—": "-",  # em dash
    "―": "-",  # horizontal bar
    "−": "-",  # minus sign
    "‘": "'",  # left single quote
    "’": "'",  # right single quote
    "‚": "'",
    "‛": "'",
    "′": "'",  # prime
    "“": '"',  # left double quote
    "”": '"',  # right double quote
    "„": '"',
    "″": '"',  # double prime
    "…": "...",  # ellipsis
    "⁄": "/",  # fraction slash
    "­": "",  # soft hyphen: delete outright
    "​": "",  # zero-width space
    "‌": "",  # zero-width non-joiner
    "‍": "",  # zero-width joiner
    "﻿": "",  # BOM
}

# Ligatures expand to several characters; every output character is mapped back
# to the offset of the single source glyph.
_LIGATURES: Dict[str, str] = {
    "ﬀ": "ff",
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
    "ﬅ": "st",
    "ﬆ": "st",
    "œ": "oe",
    "Œ": "oe",
    "æ": "ae",
    "Æ": "ae",
}

_WHITESPACE = frozenset(" \t\r\n\v\f")

# Words which, following a hyphen and a space, indicate suspended hyphenation
# ("pre- and post-crisis", "short- to medium-term") rather than a word broken
# across a line. Rejoining those would produce "preand", which matches nothing.
_SUSPENDED_FOLLOWERS = frozenset(
    {"and", "or", "to", "but", "nor", "e", "o", "ed", "und", "oder", "et", "y"}
)


def _next_word(source: str, start: int) -> str:
    end = start
    while end < len(source) and source[end].isalpha():
        end += 1
    return source[start:end].lower()


@dataclass(frozen=True)
class NormalizedText:
    """A normalised rendering of some source text plus its offset map.

    Attributes:
        text: the normalised text, safe to substring-search against.
        offsets: ``offsets[i]`` is the index in the *original* string of the
            character that produced ``text[i]``. Always the same length as
            ``text``.
        source_length: length of the original string, used to close the final
            span when a match runs to the end of the document.
    """

    text: str
    offsets: Tuple[int, ...]
    source_length: int

    def to_source_span(self, start: int, end: int) -> Tuple[int, int]:
        """Map a half-open span in normalised space to one in source space.

        The end offset is exclusive and closes just after the source glyph that
        produced the last matched character. Taking the offset of the *next*
        normalised character instead would be wrong: a collapsed whitespace run
        is represented by a single space whose offset points at the character
        after the run, so the span would swallow the trailing whitespace and
        every recovered quote would come back with a stray space on the end.

        Closing at ``last + 1`` also handles multi-character folds correctly. A
        ligature or an ellipsis expands to several normalised characters that
        all share one source offset, so the span covers the whole glyph however
        much of its expansion was matched.
        """
        if not self.text:
            return (0, 0)
        start = max(0, min(start, len(self.text) - 1))
        end = max(start + 1, min(end, len(self.text)))
        src_start = self.offsets[start]
        src_end = min(self.offsets[end - 1] + 1, self.source_length)
        return (src_start, max(src_end, src_start + 1))


def _fold_char(ch: str) -> str:
    if ch in _CHAR_FOLD:
        return _CHAR_FOLD[ch]
    if ch in _LIGATURES:
        return _LIGATURES[ch]
    return ch


def normalize(source: str, *, casefold: bool = True) -> NormalizedText:
    """Normalise ``source`` for evidence matching.

    The pipeline, in order:

    1. Unicode NFKC composition of each character, then folding of the
       punctuation and ligature tables above.
    2. Removal of line-wrap hyphenation: a ``-`` immediately followed by a
       newline and a lowercase letter is dropped along with the newline, so
       ``regu-\\nlation`` matches the word ``regulation``.
    3. Collapse of every whitespace run to a single space.
    4. Trimming of leading and trailing whitespace.
    5. Optional case folding.

    Every surviving character keeps a pointer to the source offset it came
    from, so :meth:`NormalizedText.to_source_span` can undo the whole thing.
    """
    out: List[str] = []
    offsets: List[int] = []
    n = len(source)
    i = 0
    pending_space = False

    while i < n:
        ch = source[i]

        # -- line-wrap hyphenation -------------------------------------------
        # A hyphen only breaks a word if it is attached to the end of one:
        # "assets - liabilities" is a dash, "signifi- cant" is a line break.
        # ``pending_space`` is what distinguishes them, since it is set exactly
        # when whitespace was seen since the last emitted character.
        if ch in "-‐‑­" and out and out[-1].isalpha() and not pending_space:
            j = i + 1
            while j < n and source[j] in " \t\r\n":
                j += 1
            crossed_whitespace = j > i + 1
            if crossed_whitespace and j < n and source[j].isalpha() and source[j].islower():
                # A hyphen at a line break splits one word in two, and PDF text
                # extraction preserves it. Rejoining is almost always right --
                # except for suspended hyphenation ("pre- and post-crisis"),
                # where the next word is a conjunction or preposition and the
                # hyphen is meaningful. Those are enumerated rather than
                # guessed at.
                following = _next_word(source, j)
                if following not in _SUSPENDED_FOLLOWERS:
                    i = j
                    pending_space = False
                    continue

        # -- whitespace ------------------------------------------------------
        if ch in _WHITESPACE:
            if out:
                pending_space = True
            i += 1
            continue

        # -- ordinary character ----------------------------------------------
        if pending_space:
            out.append(" ")
            offsets.append(i)
            pending_space = False

        folded = _fold_char(ch)
        if folded != ch:
            replacement = folded
        else:
            composed = unicodedata.normalize("NFKC", ch)
            replacement = "".join(_fold_char(c) for c in composed)

        for piece in replacement:
            if piece in _WHITESPACE:
                # An NFKC expansion produced whitespace; treat it as a break.
                if out:
                    pending_space = True
                continue
            out.append(piece)
            offsets.append(i)
        i += 1

    text = "".join(out)
    if casefold:
        # str.lower() is 1:1 for every character in the folded alphabet we
        # produce here, so the offset map stays valid. Guard it anyway.
        lowered = text.lower()
        if len(lowered) == len(text):
            text = lowered

    return NormalizedText(text=text, offsets=tuple(offsets), source_length=n)


def normalize_quote(quote: str, *, casefold: bool = True) -> str:
    """Normalise a model-supplied quote so it can be searched for.

    Uses the same pipeline as :func:`normalize` but discards the offset map,
    since a quote has no source document of its own.
    """
    return normalize(quote, casefold=casefold).text
