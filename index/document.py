"""Loading PDFs into an addressable, hashable document model.

Everything downstream — retrieval, grounding, provenance, the reproducibility
manifest — depends on this module producing *stable* identifiers. Parsing the
same file twice must give the same page spans, the same segment ids and the
same content hash, otherwise a citation like "page 14, characters 2201-2288"
means nothing.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, List, Optional, Sequence, Tuple

from .textnorm import NormalizedText, normalize

__all__ = ["Word", "Page", "Segment", "Document", "load_document", "sha256_file"]

# Page texts are joined with this separator so that a character offset in
# ``Document.text`` is unambiguous and page boundaries never merge two words.
PAGE_SEPARATOR = "\n\n"


def sha256_file(path: Path) -> str:
    """Content hash of a file, read in chunks so large PDFs stay cheap."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class Word:
    """A single word with its bounding box, in PDF points from the top-left."""

    text: str
    page: int
    x0: float
    x1: float
    top: float
    bottom: float

    def as_dict(self) -> dict:
        return {
            "text": self.text,
            "page": self.page,
            "x0": round(self.x0, 2),
            "x1": round(self.x1, 2),
            "top": round(self.top, 2),
            "bottom": round(self.bottom, 2),
        }


@dataclass(frozen=True)
class Page:
    """One page of the source document.

    ``char_start`` and ``char_end`` are offsets into :attr:`Document.text`, so
    any global character position can be resolved back to a page number.
    """

    number: int  # 1-based, as a human would cite it
    text: str
    char_start: int
    char_end: int
    width: float
    height: float
    words: Tuple[Word, ...] = ()

    def contains(self, offset: int) -> bool:
        return self.char_start <= offset < self.char_end


@dataclass(frozen=True)
class Segment:
    """A retrievable chunk of the document.

    Segments are the unit shown to the model. They carry their own global
    character span so a quote matched inside a segment resolves to a document
    offset without any further bookkeeping.
    """

    id: str  # e.g. "p3-s2" -- stable across runs
    page: int
    index: int  # position of this segment within its page
    text: str
    char_start: int
    char_end: int

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "page": self.page,
            "index": self.index,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "text": self.text,
        }


@dataclass
class Document:
    """A parsed PDF, addressable by character offset."""

    path: Path
    sha256: str
    text: str
    pages: Tuple[Page, ...]
    segments: Tuple[Segment, ...]
    normalized: NormalizedText
    page_count: int
    parser: str = "pdfplumber"
    _norm_index: List[int] = field(default_factory=list, repr=False)

    # -- addressing ---------------------------------------------------------

    @property
    def doc_id(self) -> str:
        """Short, stable identifier used in reports and filenames."""
        return self.sha256[:12]

    def page_for_offset(self, offset: int) -> int:
        """Page number (1-based) containing a global character offset."""
        for page in self.pages:
            if page.contains(offset):
                return page.number
        return self.pages[-1].number if self.pages else 0

    def snippet(self, start: int, end: int, context: int = 120) -> str:
        """Source text around a span, with an ellipsis where it was cut."""
        lo = max(0, start - context)
        hi = min(len(self.text), end + context)
        prefix = "..." if lo > 0 else ""
        suffix = "..." if hi < len(self.text) else ""
        return f"{prefix}{self.text[lo:hi].strip()}{suffix}"

    def segments_for_page(self, page: int) -> List[Segment]:
        return [s for s in self.segments if s.page == page]

    def word_boxes(self, start: int, end: int) -> List[Word]:
        """Words whose text falls inside a global character span.

        Used by the UI to draw a highlight over the exact passage. Matching is
        done on the page's own text so it survives PDFs with irregular word
        ordering.
        """
        page_no = self.page_for_offset(start)
        page = next((p for p in self.pages if p.number == page_no), None)
        if page is None:
            return []
        local_start = max(0, start - page.char_start)
        local_end = min(len(page.text), end - page.char_start)
        target = page.text[local_start:local_end]
        wanted = [w for w in re.findall(r"\S+", target)]
        if not wanted:
            return []
        hits: List[Word] = []
        cursor = 0
        for word in page.words:
            if cursor < len(wanted) and word.text.strip() == wanted[cursor].strip():
                hits.append(word)
                cursor += 1
            elif hits and cursor < len(wanted):
                # Tolerate a mismatch caused by punctuation splitting.
                if wanted[cursor].startswith(word.text) or word.text.startswith(wanted[cursor]):
                    hits.append(word)
                    cursor += 1
        return hits

    def iter_segments(self) -> Iterator[Segment]:
        return iter(self.segments)


# -- parsing ----------------------------------------------------------------

_BLANK_LINE = re.compile(r"\n[ \t]*\n")
_SENTENCE_END = re.compile(r"[.!?:;]['\"\)\]]?$")
_HEADING_START = re.compile(r"^(?:[A-Z0-9]|\d+[.)]|[IVXLC]+[.)])")


def _paragraph_blocks(page_text: str) -> List[Tuple[int, str]]:
    """Find paragraph boundaries in text extracted from a PDF.

    Blank lines are the reliable signal, but most PDF text extractors do not
    emit them: a paragraph arrives as a run of single-newline-separated lines,
    identical in shape to a run of separate short paragraphs. When no blank
    line is present anywhere on the page, boundaries are inferred instead from
    two cues that survive extraction:

    * the previous line ends with sentence-final punctuation, and the next line
      begins like a new sentence or a numbered heading;
    * the previous line is noticeably shorter than the page's typical line,
      which is what the last line of a justified paragraph looks like.

    The inference is not perfect and does not need to be. A boundary in the
    wrong place costs a little retrieval precision; it cannot corrupt a value,
    because grounding is done against the whole document rather than against
    segment text.
    """
    if _BLANK_LINE.search(page_text):
        blocks: List[Tuple[int, str]] = []
        cursor = 0
        for raw in _BLANK_LINE.split(page_text):
            start = page_text.find(raw, cursor)
            if start < 0:
                start = cursor
            cursor = start + len(raw)
            if raw.strip():
                blocks.append((start, raw))
        return blocks

    lines: List[Tuple[int, str]] = []
    offset = 0
    for line in page_text.split("\n"):
        lines.append((offset, line))
        offset += len(line) + 1

    filled = [len(text.strip()) for _, text in lines if text.strip()]
    if not filled:
        return []
    typical = sorted(filled)[len(filled) // 2]
    short_line = typical * 0.72

    blocks = []
    start_offset = lines[0][0]
    buffer: List[str] = []
    previous = ""

    for line_offset, line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        starts_new = bool(
            buffer
            and (
                (_SENTENCE_END.search(previous) and _HEADING_START.match(stripped))
                or len(previous) < short_line
            )
        )
        if starts_new:
            blocks.append((start_offset, "\n".join(buffer)))
            buffer = []
            start_offset = line_offset
        buffer.append(line)
        previous = stripped

    if buffer:
        blocks.append((start_offset, "\n".join(buffer)))
    return blocks


def _split_page_into_segments(
    page_text: str,
    page_number: int,
    page_offset: int,
    target_chars: int,
    overlap: int,
) -> List[Segment]:
    """Split one page into segments on paragraph boundaries.

    Paragraphs are preferred as split points because financial and regulatory
    documents put one obligation, definition or line item per paragraph;
    cutting mid-paragraph reliably strips the subject from its predicate.
    Paragraphs longer than ``target_chars`` are split again on sentence ends,
    and only failing that on a hard character boundary.
    """
    blocks = _paragraph_blocks(page_text)

    if not blocks and page_text.strip():
        blocks = [(0, page_text)]

    # Grow blocks into segments up to the target size.
    segments: List[Segment] = []
    buffer: List[Tuple[int, str]] = []
    buffer_len = 0

    def flush() -> None:
        nonlocal buffer, buffer_len
        if not buffer:
            return
        start_local = buffer[0][0]
        end_local = buffer[-1][0] + len(buffer[-1][1])
        text = page_text[start_local:end_local]
        idx = len(segments)
        segments.append(
            Segment(
                id=f"p{page_number}-s{idx}",
                page=page_number,
                index=idx,
                text=text,
                char_start=page_offset + start_local,
                char_end=page_offset + end_local,
            )
        )
        buffer = []
        buffer_len = 0

    for start_local, block in blocks:
        if len(block) > target_chars:
            flush()
            # Hard-split an oversized paragraph on sentence boundaries.
            pieces = _split_long_block(block, target_chars, overlap)
            for rel_start, piece in pieces:
                idx = len(segments)
                abs_start = start_local + rel_start
                segments.append(
                    Segment(
                        id=f"p{page_number}-s{idx}",
                        page=page_number,
                        index=idx,
                        text=piece,
                        char_start=page_offset + abs_start,
                        char_end=page_offset + abs_start + len(piece),
                    )
                )
            continue

        if buffer_len + len(block) > target_chars and buffer:
            flush()
        buffer.append((start_local, block))
        buffer_len += len(block)

    flush()
    return segments


def _split_long_block(block: str, target: int, overlap: int) -> List[Tuple[int, str]]:
    """Split an oversized paragraph, preferring sentence boundaries."""
    bounds = [m.end() for m in re.finditer(r"[.!?;:]\s+", block)]
    bounds.append(len(block))
    pieces: List[Tuple[int, str]] = []
    start = 0
    while start < len(block):
        limit = start + target
        # Furthest sentence end that still fits.
        cut = next((b for b in reversed(bounds) if start < b <= limit), None)
        if cut is None:
            cut = min(limit, len(block))
        pieces.append((start, block[start:cut]))
        if cut >= len(block):
            break
        start = max(cut - overlap, cut) if overlap <= 0 else max(start + 1, cut - overlap)
    return pieces


def load_document(
    path: str | Path,
    *,
    segment_chars: int = 1600,
    segment_overlap: int = 0,
    extract_words: bool = True,
    password: Optional[str] = None,
) -> Document:
    """Parse a PDF into a :class:`Document`.

    Args:
        path: the PDF to read.
        segment_chars: target size of a retrieval segment, in characters.
        segment_overlap: overlap applied only when a paragraph is too long to
            fit in one segment and has to be cut. Zero by default, so segments
            exactly tile the document: every character belongs to one segment
            and character counts do not double-count. Set it above zero only if
            you find facts being split across a cut, and note that it breaks
            the tiling invariant when you do.
        extract_words: also pull word bounding boxes, needed to draw source
            highlights in the desktop app. Roughly doubles parse time.
        password: for encrypted PDFs.

    Raises:
        FileNotFoundError: if ``path`` does not exist.
        ValueError: if the PDF yields no extractable text, which almost always
            means it is a scan and needs OCR first.
    """
    import pdfplumber  # imported lazily: keeps ``--help`` fast

    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"no such file: {path}")

    digest = sha256_file(path)
    page_texts: List[str] = []
    page_meta: List[Tuple[float, float, Tuple[Word, ...]]] = []

    with pdfplumber.open(str(path), password=password or "") as pdf:
        for page_number, page in enumerate(pdf.pages, start=1):
            text = page.extract_text(x_tolerance=1.5, y_tolerance=3.0) or ""
            words: Tuple[Word, ...] = ()
            if extract_words:
                words = tuple(
                    Word(
                        text=w.get("text", ""),
                        page=page_number,
                        x0=float(w.get("x0", 0.0)),
                        x1=float(w.get("x1", 0.0)),
                        top=float(w.get("top", 0.0)),
                        bottom=float(w.get("bottom", 0.0)),
                    )
                    for w in page.extract_words(x_tolerance=1.5, y_tolerance=3.0)
                )
            page_texts.append(text)
            page_meta.append((float(page.width), float(page.height), words))

    if not any(t.strip() for t in page_texts):
        raise ValueError(
            f"{path.name}: no extractable text. This is almost certainly a scanned "
            f"PDF -- run OCR over it first (e.g. `ocrmypdf in.pdf out.pdf`)."
        )

    # Assemble the global text and the page offset table in one pass.
    pages: List[Page] = []
    segments: List[Segment] = []
    chunks: List[str] = []
    offset = 0
    for i, text in enumerate(page_texts):
        width, height, words = page_meta[i]
        start = offset
        end = start + len(text)
        pages.append(
            Page(
                number=i + 1,
                text=text,
                char_start=start,
                char_end=end,
                width=width,
                height=height,
                words=words,
            )
        )
        segments.extend(
            _split_page_into_segments(
                text, i + 1, start, segment_chars, segment_overlap
            )
        )
        chunks.append(text)
        offset = end + len(PAGE_SEPARATOR)
        if i < len(page_texts) - 1:
            chunks.append(PAGE_SEPARATOR)

    full_text = "".join(chunks)

    return Document(
        path=path,
        sha256=digest,
        text=full_text,
        pages=tuple(pages),
        segments=tuple(segments),
        normalized=normalize(full_text),
        page_count=len(pages),
    )


def load_documents(paths: Sequence[str | Path], **kwargs) -> List[Document]:
    """Parse several PDFs, sorted by path so run order is deterministic."""
    return [load_document(p, **kwargs) for p in sorted(Path(p) for p in paths)]
