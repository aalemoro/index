"""Parsing PDFs into an addressable document.

Determinism is the property under test throughout. Parsing the same file twice
must give the same hash, the same page spans and the same segment ids, because
those are what citations are made of.
"""

from __future__ import annotations

import unittest

from . import support
from index.document import PAGE_SEPARATOR, load_document, sha256_file


class TestParsing(unittest.TestCase):
    def setUp(self):
        self.alpha = support.document("alpha_bank")
        self.beta = support.document("beta_holdings")

    def test_extracts_text(self):
        self.assertIn("Alpha Meridian Bank", self.alpha.text)
        self.assertIn("Beta Holdings PLC", self.beta.text)

    def test_reports_page_count(self):
        self.assertGreaterEqual(self.alpha.page_count, 1)
        self.assertEqual(len(self.alpha.pages), self.alpha.page_count)

    def test_content_hash_matches_the_file(self):
        self.assertEqual(self.alpha.sha256, sha256_file(self.alpha.path))
        self.assertEqual(len(self.alpha.sha256), 64)

    def test_different_documents_hash_differently(self):
        self.assertNotEqual(self.alpha.sha256, self.beta.sha256)

    def test_doc_id_is_a_short_prefix_of_the_hash(self):
        self.assertTrue(self.alpha.sha256.startswith(self.alpha.doc_id))

    def test_parsing_is_deterministic(self):
        again = load_document(self.alpha.path)
        self.assertEqual(again.sha256, self.alpha.sha256)
        self.assertEqual(again.text, self.alpha.text)
        self.assertEqual(
            [s.id for s in again.segments], [s.id for s in self.alpha.segments]
        )
        self.assertEqual(
            [(s.char_start, s.char_end) for s in again.segments],
            [(s.char_start, s.char_end) for s in self.alpha.segments],
        )

    def test_missing_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            load_document("/nonexistent/definitely_not_here.pdf")


class TestPageAddressing(unittest.TestCase):
    def setUp(self):
        self.doc = support.document("alpha_bank")

    def test_page_spans_tile_the_document_text(self):
        for i, page in enumerate(self.doc.pages):
            self.assertEqual(
                self.doc.text[page.char_start : page.char_end],
                page.text,
                f"page {page.number} span does not match its text",
            )
            if i + 1 < len(self.doc.pages):
                gap = self.doc.text[page.char_end : self.doc.pages[i + 1].char_start]
                self.assertEqual(gap, PAGE_SEPARATOR)

    def test_page_numbers_are_one_based_and_contiguous(self):
        self.assertEqual(
            [p.number for p in self.doc.pages], list(range(1, len(self.doc.pages) + 1))
        )

    def test_offset_resolves_to_the_right_page(self):
        for page in self.doc.pages:
            if page.char_end > page.char_start:
                self.assertEqual(self.doc.page_for_offset(page.char_start), page.number)

    def test_known_string_resolves_to_page_one(self):
        offset = self.doc.text.find("Alpha Meridian Bank")
        self.assertNotEqual(offset, -1)
        self.assertEqual(self.doc.page_for_offset(offset), 1)

    def test_snippet_includes_context(self):
        offset = self.doc.text.find("48.216,4")
        snippet = self.doc.snippet(offset, offset + 8, context=40)
        self.assertIn("48.216,4", snippet)
        self.assertGreater(len(snippet), 8)


class TestSegments(unittest.TestCase):
    def setUp(self):
        self.doc = support.document("alpha_bank")

    def test_segments_exist(self):
        self.assertTrue(self.doc.segments)

    def test_segment_ids_are_unique(self):
        ids = [s.id for s in self.doc.segments]
        self.assertEqual(len(ids), len(set(ids)))

    def test_segment_ids_encode_their_page(self):
        for segment in self.doc.segments:
            self.assertTrue(segment.id.startswith(f"p{segment.page}-"))

    def test_segment_spans_match_the_document_text(self):
        for segment in self.doc.segments:
            self.assertEqual(
                self.doc.text[segment.char_start : segment.char_end], segment.text
            )

    def test_segments_are_ordered_and_non_overlapping(self):
        previous_end = -1
        for segment in sorted(self.doc.segments, key=lambda s: s.char_start):
            self.assertGreaterEqual(segment.char_start, previous_end)
            previous_end = segment.char_end

    def test_segments_for_page_filters(self):
        page_one = self.doc.segments_for_page(1)
        self.assertTrue(page_one)
        self.assertTrue(all(s.page == 1 for s in page_one))

    def test_smaller_target_produces_more_segments(self):
        fine = load_document(self.doc.path, segment_chars=400)
        self.assertGreater(len(fine.segments), 0)
        self.assertGreaterEqual(len(fine.segments), len(self.doc.segments))


class TestWordBoxes(unittest.TestCase):
    def test_words_are_extracted_with_geometry(self):
        doc = support.document("alpha_bank")
        page = doc.pages[0]
        self.assertTrue(page.words)
        word = page.words[0]
        self.assertEqual(word.page, 1)
        self.assertGreater(word.x1, word.x0)
        self.assertGreater(word.bottom, word.top)

    def test_word_boxes_can_be_found_for_a_span(self):
        doc = support.document("alpha_bank")
        offset = doc.text.find("Total consolidated assets")
        self.assertNotEqual(offset, -1)
        boxes = doc.word_boxes(offset, offset + len("Total consolidated assets"))
        self.assertTrue(boxes)
        self.assertEqual(boxes[0].text.strip(), "Total")

    def test_word_extraction_can_be_disabled(self):
        doc = load_document(support.pdf_paths()["alpha_bank"], extract_words=False)
        self.assertEqual(doc.pages[0].words, ())


if __name__ == "__main__":
    unittest.main()
