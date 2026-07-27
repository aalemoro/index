//
//  SourceDocument.swift
//  Index
//
//  Loading a PDF into an addressable, hashable document.
//
//  Uses PDFKit rather than shipping a parser, which keeps the app small, gives
//  a real page view for free, and means the text the extractor reads is exactly
//  the text the source inspector will highlight.
//
//  Everything downstream depends on this producing *stable* identifiers.
//  Parsing the same file twice must give the same hash, the same page spans and
//  the same segment ids -- otherwise a citation like "page 14, characters
//  2201-2288" means nothing.
//

import CryptoKit
import Foundation
import PDFKit

/// One page of a source document.
struct DocumentPage: Identifiable, Hashable {
    let number: Int          // 1-based, as a human would cite it
    let text: String
    let charStart: Int
    let charEnd: Int

    var id: Int { number }

    func contains(_ offset: Int) -> Bool {
        offset >= charStart && offset < charEnd
    }
}

/// A retrievable chunk of a document, and the unit shown to the model.
struct DocumentSegment: Identifiable, Hashable {
    let id: String           // e.g. "p3-s2", stable across runs
    let page: Int
    let index: Int
    let text: String
    let charStart: Int
    let charEnd: Int
}

/// A parsed PDF, addressable by character offset.
final class SourceDocument: Identifiable {

    enum LoadError: LocalizedError {
        case unreadable(URL)
        case noText(String)

        var errorDescription: String? {
            switch self {
            case .unreadable(let url):
                return "\(url.lastPathComponent) could not be opened as a PDF."
            case .noText(let name):
                return "\(name) contains no extractable text. It is almost certainly a "
                     + "scan -- run OCR over it first, then try again."
            }
        }
    }

    /// Page texts are joined with this so that a character offset in `text` is
    /// unambiguous and page boundaries never merge two words.
    static let pageSeparator = "\n\n"

    let url: URL
    let sha256: String
    let text: String
    let pages: [DocumentPage]
    let segments: [DocumentSegment]
    let normalized: NormalizedText
    let pdf: PDFDocument

    var id: String { sha256 }
    var name: String { url.lastPathComponent }
    var pageCount: Int { pages.count }
    /// Short, stable identifier used in reports and filenames.
    var documentID: String { String(sha256.prefix(12)) }

    private let characters: [Character]

    // MARK: - Loading

    init(url: URL, segmentCharacters: Int = 1600) throws {
        guard let pdf = PDFDocument(url: url) else { throw LoadError.unreadable(url) }
        self.url = url
        self.pdf = pdf

        let data = (try? Data(contentsOf: url)) ?? Data()
        self.sha256 = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()

        var pageTexts: [String] = []
        for index in 0..<pdf.pageCount {
            pageTexts.append(pdf.page(at: index)?.string ?? "")
        }
        guard pageTexts.contains(where: { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty })
        else { throw LoadError.noText(url.lastPathComponent) }

        var builtPages: [DocumentPage] = []
        var builtSegments: [DocumentSegment] = []
        var assembled = ""
        var offset = 0

        for (index, pageText) in pageTexts.enumerated() {
            let start = offset
            let end = start + pageText.count
            builtPages.append(DocumentPage(number: index + 1, text: pageText,
                                           charStart: start, charEnd: end))
            builtSegments.append(contentsOf: SourceDocument.split(
                pageText: pageText, pageNumber: index + 1,
                pageOffset: start, target: segmentCharacters
            ))
            assembled += pageText
            offset = end
            if index < pageTexts.count - 1 {
                assembled += SourceDocument.pageSeparator
                offset += SourceDocument.pageSeparator.count
            }
        }

        self.text = assembled
        self.characters = Array(assembled)
        self.pages = builtPages
        self.segments = builtSegments
        self.normalized = TextNormalizer.normalize(assembled)
    }

    // MARK: - Addressing

    /// Page number (1-based) containing a global character offset.
    func page(containing offset: Int) -> Int {
        pages.first { $0.contains(offset) }?.number ?? pages.last?.number ?? 1
    }

    func segments(onPage page: Int) -> [DocumentSegment] {
        segments.filter { $0.page == page }
    }

    /// The source text of a span, with surrounding context.
    func snippet(_ range: Range<Int>, context: Int = 120) -> String {
        let lo = max(0, range.lowerBound - context)
        let hi = min(characters.count, range.upperBound + context)
        guard lo < hi else { return "" }
        let body = String(characters[lo..<hi]).trimmingCharacters(in: .whitespacesAndNewlines)
        return (lo > 0 ? "..." : "") + body + (hi < characters.count ? "..." : "")
    }

    /// A PDFKit selection covering a character span, for highlighting.
    ///
    /// PDFKit indexes text per page, so the global offset is first resolved to
    /// a page and then to that page's local range. Selections are what the
    /// source inspector draws, so an off-by-one here is visible immediately --
    /// which is the point of doing it this way rather than by re-searching for
    /// the quote text, which would find the wrong occurrence in a document that
    /// repeats it.
    func selection(for range: Range<Int>) -> PDFSelection? {
        let pageNumber = page(containing: range.lowerBound)
        guard let page = pages.first(where: { $0.number == pageNumber }),
              let pdfPage = pdf.page(at: pageNumber - 1) else { return nil }

        let localStart = max(0, range.lowerBound - page.charStart)
        let localEnd = min(page.text.count, range.upperBound - page.charStart)
        guard localStart < localEnd else { return nil }

        // Offsets are counted in Characters throughout the engine, but
        // `selection(for:)` wants an NSRange, which is UTF-16. Converting via
        // String.Index keeps the highlight aligned on any page containing a
        // character outside the basic multilingual plane, where a naive
        // NSRange(location:length:) drifts and keeps drifting.
        let text = page.text
        guard let lower = text.index(text.startIndex, offsetBy: localStart,
                                     limitedBy: text.endIndex),
              let upper = text.index(text.startIndex, offsetBy: localEnd,
                                     limitedBy: text.endIndex) else { return nil }

        return pdfPage.selection(for: NSRange(lower..<upper, in: text))
    }

    // MARK: - Segmentation

    /// Split one page into segments on paragraph boundaries.
    ///
    /// Paragraphs are preferred as split points because financial and
    /// regulatory documents put one obligation, definition or line item per
    /// paragraph; cutting mid-paragraph strips the subject from its predicate.
    private static func split(pageText: String,
                              pageNumber: Int,
                              pageOffset: Int,
                              target: Int) -> [DocumentSegment] {
        let blocks = paragraphBlocks(in: pageText)
        guard !blocks.isEmpty else { return [] }

        var segments: [DocumentSegment] = []
        var bufferStart: Int?
        var bufferEnd = 0
        var bufferLength = 0

        func flush() {
            guard let start = bufferStart, bufferEnd > start else { return }
            let index = segments.count
            let characters = Array(pageText)
            segments.append(DocumentSegment(
                id: "p\(pageNumber)-s\(index)",
                page: pageNumber,
                index: index,
                text: String(characters[start..<bufferEnd]),
                charStart: pageOffset + start,
                charEnd: pageOffset + bufferEnd
            ))
            bufferStart = nil
            bufferLength = 0
        }

        for block in blocks {
            if bufferLength + block.length > target, bufferStart != nil {
                flush()
            }
            if bufferStart == nil { bufferStart = block.start }
            bufferEnd = block.start + block.length
            bufferLength += block.length
        }
        flush()
        return segments
    }

    private struct Block {
        let start: Int
        let length: Int
    }

    /// Find paragraph boundaries in text extracted from a PDF.
    ///
    /// Blank lines are the reliable signal, but most extractors do not emit
    /// them: a paragraph arrives as a run of single-newline-separated lines,
    /// identical in shape to a run of short paragraphs. When the page has no
    /// blank line anywhere, boundaries are inferred from two cues that survive
    /// extraction -- a line ending in sentence-final punctuation followed by
    /// one that starts like a new sentence, and a line noticeably shorter than
    /// the page's typical line, which is what the last line of a justified
    /// paragraph looks like.
    ///
    /// The inference does not need to be perfect. A boundary in the wrong place
    /// costs a little retrieval precision; it cannot corrupt a value, because
    /// grounding runs against the whole document rather than against segments.
    private static func paragraphBlocks(in pageText: String) -> [Block] {
        let characters = Array(pageText)
        guard !characters.isEmpty else { return [] }

        var lines: [(start: Int, text: String)] = []
        var lineStart = 0
        var current = ""
        for (index, character) in characters.enumerated() {
            if character == "\n" {
                lines.append((lineStart, current))
                current = ""
                lineStart = index + 1
            } else {
                current.append(character)
            }
        }
        lines.append((lineStart, current))

        let filled = lines.map(\.text)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        guard !filled.isEmpty else { return [] }
        let typical = filled.map(\.count).sorted()[filled.count / 2]
        let shortLine = Double(typical) * 0.72

        var blocks: [Block] = []
        var blockStart: Int?
        var blockEnd = 0
        var previous = ""

        for line in lines {
            let stripped = line.text.trimmingCharacters(in: .whitespaces)
            if stripped.isEmpty {
                if blockStart != nil { blocks.append(Block(start: blockStart!, length: blockEnd - blockStart!)) }
                blockStart = nil
                previous = ""
                continue
            }
            let startsNew = blockStart != nil && (
                (endsSentence(previous) && startsHeading(stripped))
                || Double(previous.count) < shortLine
            )
            if startsNew, let start = blockStart {
                blocks.append(Block(start: start, length: blockEnd - start))
                blockStart = nil
            }
            if blockStart == nil { blockStart = line.start }
            blockEnd = line.start + line.text.count
            previous = stripped
        }
        if let start = blockStart, blockEnd > start {
            blocks.append(Block(start: start, length: blockEnd - start))
        }
        return blocks
    }

    private static func endsSentence(_ line: String) -> Bool {
        guard var last = line.last else { return false }
        if "'\")]".contains(last) {
            let trimmed = line.dropLast()
            guard let previous = trimmed.last else { return false }
            last = previous
        }
        return ".!?:;".contains(last)
    }

    private static func startsHeading(_ line: String) -> Bool {
        guard let first = line.first else { return false }
        return first.isUppercase || first.isNumber
    }
}
