//
//  Grounder.swift
//  Index
//
//  Verifying that an extracted value is supported by the source document.
//
//  A direct port of `index/grounding.py`, held to parity with it by the golden
//  fixtures. The app never displays a value as extracted unless the passage the
//  model quoted has been located here, which is what lets the source inspector
//  jump to the exact page and highlight the exact words.
//

import Foundation

/// An exact, citable location in a source document.
struct SourceSpan: Hashable, Codable {
    let charStart: Int
    let charEnd: Int
    let page: Int
    /// The source text as it actually appears, not the model's transcription.
    let text: String

    /// Human-readable citation, e.g. `report.pdf p.14 [2201-2288]`.
    func citation(documentName: String) -> String {
        "\(documentName) p.\(page) [\(charStart)-\(charEnd)]"
    }
}

/// Outcome of trying to locate one quote in one document.
struct GroundingResult: Hashable, Codable {
    enum Method: String, Codable {
        case exact, fuzzy, none, tooShort
    }

    let grounded: Bool
    let method: Method
    let ratio: Double
    let span: SourceSpan?
    let occurrences: Int
    let note: String

    /// True when the quote matched in more than one place. Not an error, but it
    /// weakens the citation: the reported span is the first occurrence and may
    /// not be the one the model read.
    var isAmbiguous: Bool { occurrences > 1 }

    static func failure(_ method: Method, ratio: Double = 0, note: String) -> GroundingResult {
        GroundingResult(grounded: false, method: method, ratio: ratio,
                        span: nil, occurrences: 0, note: note)
    }
}

/// Locates quotes within one document.
///
/// Builds a word-trigram position index once, then answers each query in time
/// proportional to the number of anchor hits rather than to document length.
/// Construct one per document and reuse it across fields.
final class Grounder {

    /// Similarity below which a quote counts as not found. Calibrated so a
    /// model that re-punctuates or drops a word still matches, while a quote it
    /// invented does not. See docs/METHODOLOGY.md.
    static let defaultMinimumRatio = 0.82

    /// Quotes shorter than this cannot establish provenance: almost every
    /// filing contains "the Company" somewhere.
    static let minimumQuoteLength = 12

    private static let anchorLength = 3

    private let normalized: NormalizedText
    private let sourceText: [Character]
    private let pageForOffset: (Int) -> Int
    private let minimumRatio: Double
    private var anchors: [String: [Int]] = [:]

    init(normalized: NormalizedText,
         sourceText: String,
         minimumRatio: Double = Grounder.defaultMinimumRatio,
         pageForOffset: @escaping (Int) -> Int) {
        self.normalized = normalized
        self.sourceText = Array(sourceText)
        self.minimumRatio = minimumRatio
        self.pageForOffset = pageForOffset
        buildIndex()
    }

    convenience init(document: SourceDocument,
                     minimumRatio: Double = Grounder.defaultMinimumRatio) {
        self.init(normalized: document.normalized,
                  sourceText: document.text,
                  minimumRatio: minimumRatio,
                  pageForOffset: { [weak document] offset in
                      document?.page(containing: offset) ?? 1
                  })
    }

    // MARK: - Index

    private func buildIndex() {
        let tokens = Grounder.tokenize(normalized.characters)
        guard tokens.count >= Grounder.anchorLength else { return }
        anchors.reserveCapacity(tokens.count)
        for i in 0...(tokens.count - Grounder.anchorLength) {
            let key = tokens[i..<(i + Grounder.anchorLength)]
                .map(\.text).joined(separator: " ")
            anchors[key, default: []].append(tokens[i].start)
        }
    }

    // MARK: - Public API

    /// Locate `quote` in the document.
    ///
    /// - Parameter hintSpan: an optional source-space span, typically the
    ///   excerpt the model was shown. When the quote occurs several times, the
    ///   occurrence inside the hint is preferred, which removes most ambiguity
    ///   in documents full of repeated boilerplate.
    func ground(_ quote: String, hintSpan: Range<Int>? = nil) -> GroundingResult {
        guard !quote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return .failure(.none, note: "empty quote")
        }

        let needle = Array(TextNormalizer.normalizeQuote(quote))
        guard needle.count >= Grounder.minimumQuoteLength else {
            return .failure(
                .tooShort,
                note: "quote shorter than \(Grounder.minimumQuoteLength) characters; "
                    + "too weak to establish provenance"
            )
        }

        if let (span, count) = findExact(needle: needle, hintSpan: hintSpan) {
            return GroundingResult(grounded: true, method: .exact, ratio: 1.0,
                                   span: span, occurrences: count, note: "")
        }

        guard let (span, ratio) = findFuzzy(needle: needle) else {
            return .failure(.none, note: "quote not found in source document")
        }
        guard ratio >= minimumRatio else {
            return .failure(
                .none,
                ratio: ratio,
                note: String(format: "best match %.3f below threshold %.2f", ratio, minimumRatio)
            )
        }
        return GroundingResult(grounded: true, method: .fuzzy, ratio: ratio,
                               span: span, occurrences: 1, note: "")
    }

    // MARK: - Search strategies

    private func findExact(needle: [Character], hintSpan: Range<Int>?) -> (SourceSpan, Int)? {
        let haystack = normalized.characters
        guard needle.count <= haystack.count else { return nil }

        var positions: [Int] = []
        var start = 0
        while start <= haystack.count - needle.count {
            if matches(haystack, needle, at: start) {
                positions.append(start)
                // Counting past 64 tells us nothing new: the quote is
                // boilerplate and the citation is already ambiguous. Note that
                // `occurrences` is therefore a floor, not an exact count.
                if positions.count >= 64 { break }
            }
            start += 1
        }
        guard let first = positions.first else { return nil }

        var chosen = first
        if let hint = hintSpan {
            for position in positions {
                let span = normalized.toSourceSpan(start: position, end: position + needle.count)
                if hint.contains(span.lowerBound) {
                    chosen = position
                    break
                }
            }
        }
        return (makeSpan(from: chosen, to: chosen + needle.count), positions.count)
    }

    /// Anchor-seeded fuzzy search.
    ///
    /// Rather than sliding a window across the document, the quote's own word
    /// trigrams are looked up in the position index. Each anchor records where
    /// it sits *inside the quote*, so a hit can be turned into a window aligned
    /// to the quote rather than merely centred on the anchor -- without that,
    /// an anchor near the end of a long quote yields a window missing the
    /// quote's beginning and the similarity comes out far too low.
    private func findFuzzy(needle: [Character]) -> (SourceSpan, Double)? {
        let tokens = Grounder.tokenize(needle)
        guard tokens.count >= Grounder.anchorLength else { return nil }

        var keys: [(key: String, offset: Int)] = []
        for i in 0...(tokens.count - Grounder.anchorLength) {
            let key = tokens[i..<(i + Grounder.anchorLength)]
                .map(\.text).joined(separator: " ")
            keys.append((key, tokens[i].start))
        }
        // Rare anchors first: they point at fewer, better candidate windows.
        keys.sort {
            let left = anchors[$0.key]?.count ?? Int.max
            let right = anchors[$1.key]?.count ?? Int.max
            return left == right ? $0.key < $1.key : left < right
        }

        let span = needle.count
        let pad = max(24, span / 5)
        let bucketSize = max(32, span / 3)
        var candidates: [Int] = []
        var seenBuckets = Set<Int>()

        for (key, keyOffset) in keys.prefix(24) {
            for position in (anchors[key] ?? []).prefix(16) {
                let start = position - keyOffset
                let bucket = Int((Double(start) / Double(bucketSize)).rounded(.down))
                if seenBuckets.insert(bucket).inserted {
                    candidates.append(start)
                }
            }
            if candidates.count >= 64 { break }
        }
        guard !candidates.isEmpty else { return nil }

        let haystack = normalized.characters
        var bestRatio = 0.0
        var bestBounds: Range<Int>?

        for start in candidates.sorted() {
            let lo = max(0, start - pad)
            let hi = min(haystack.count, start + span + pad)
            guard lo < hi else { continue }
            let window = Array(haystack[lo..<hi])

            // The padded window is scored only after being trimmed back to the
            // region that actually matched. Scoring the padded window directly
            // caps the similarity at roughly span/(span+2*pad), which puts a
            // perfect match below any sensible threshold.
            let bounds = SequenceSimilarity.matchingBounds(window, needle)
            guard bounds.count > 0 else { continue }
            let tightened = Array(window[bounds])
            let ratio = SequenceSimilarity.ratio(tightened, needle)
            if ratio > bestRatio {
                bestRatio = ratio
                bestBounds = (lo + bounds.lowerBound)..<(lo + bounds.upperBound)
            }
        }

        guard let bounds = bestBounds else { return nil }
        return (makeSpan(from: bounds.lowerBound, to: bounds.upperBound), bestRatio)
    }

    // MARK: - Helpers

    private func matches(_ haystack: [Character], _ needle: [Character], at index: Int) -> Bool {
        for i in 0..<needle.count where haystack[index + i] != needle[i] {
            return false
        }
        return true
    }

    private func makeSpan(from start: Int, to end: Int) -> SourceSpan {
        let range = normalized.toSourceSpan(start: start, end: end)
        let clamped = max(0, range.lowerBound)..<min(sourceText.count, range.upperBound)
        let text = clamped.isEmpty ? "" : String(sourceText[clamped])
        return SourceSpan(charStart: clamped.lowerBound,
                          charEnd: clamped.upperBound,
                          page: pageForOffset(clamped.lowerBound),
                          text: text)
    }

    struct Token {
        let start: Int
        let text: String
    }

    static func tokenize(_ characters: [Character]) -> [Token] {
        var tokens: [Token] = []
        var index = 0
        while index < characters.count {
            guard characters[index].isLetter || characters[index].isNumber else {
                index += 1
                continue
            }
            let start = index
            while index < characters.count,
                  characters[index].isLetter || characters[index].isNumber {
                index += 1
            }
            tokens.append(Token(start: start, text: String(characters[start..<index]).lowercased()))
        }
        return tokens
    }
}
