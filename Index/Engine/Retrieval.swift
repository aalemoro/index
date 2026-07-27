//
//  Retrieval.swift
//  Index
//
//  Choosing which parts of a document to show the model.
//
//  A 200-page prospectus does not fit in a context window, and sending as much
//  as fits is not a neutral choice: it biases extraction towards whatever
//  happens to appear early in the file. Index scores every segment against the
//  schema's own vocabulary and sends the best ones, in document order, up to an
//  explicit character budget.
//
//  Scoring is lexical (BM25) rather than embedding-based, for three reasons
//  that matter more here than raw retrieval quality: it runs offline, so the
//  app works without a second network service; it is deterministic to the last
//  decimal, so the same corpus yields the same prompts; and it is inspectable,
//  so the UI can show exactly why a passage was chosen.
//

import Foundation

/// One segment with its retrieval score.
struct ScoredSegment: Identifiable {
    let segment: DocumentSegment
    let score: Double
    let matchedTerms: [String]

    var id: String { segment.id }
}

/// BM25 index over one document's segments.
struct SegmentRanker {

    /// Term-frequency saturation. The standard value; exposed so a replication
    /// can record it.
    static let k1 = 1.2
    /// Length normalisation.
    static let b = 0.75

    private let segments: [DocumentSegment]
    private let termFrequencies: [[String: Int]]
    private let lengths: [Int]
    private let averageLength: Double
    private let documentFrequencies: [String: Int]
    private let segmentCount: Int

    init(document: SourceDocument) {
        self.segments = document.segments
        let tokenized = document.segments.map { SegmentRanker.tokenize($0.text) }
        self.termFrequencies = tokenized.map { tokens in
            Dictionary(tokens.map { ($0, 1) }, uniquingKeysWith: +)
        }
        self.lengths = tokenized.map(\.count)
        self.averageLength = lengths.isEmpty
            ? 1
            : Double(lengths.reduce(0, +)) / Double(lengths.count)
        var frequencies: [String: Int] = [:]
        for tokens in tokenized {
            for term in Set(tokens) { frequencies[term, default: 0] += 1 }
        }
        self.documentFrequencies = frequencies
        self.segmentCount = max(document.segments.count, 1)
    }

    /// Inverse document frequency, in the variant Lucene uses.
    ///
    /// The `1 +` inside the logarithm is what distinguishes this from the
    /// textbook BM25 idf. Without it a term occurring in more than half the
    /// segments gets a negative weight, so a segment that mentions a common
    /// term more often ranks *below* one that never mentions it. That effect is
    /// invisible on a large corpus and severe here, where the collection is the
    /// handful of segments of a single document.
    func inverseDocumentFrequency(_ term: String) -> Double {
        let df = Double(documentFrequencies[term] ?? 0)
        let n = Double(segmentCount)
        return max(0, log(1 + (n - df + 0.5) / (df + 0.5)))
    }

    /// Score every segment against `terms`, best first.
    ///
    /// Ties are broken by document order, so the ranking is total and stable.
    func score(terms: [String]) -> [ScoredSegment] {
        var results: [ScoredSegment] = []
        for (index, segment) in segments.enumerated() {
            let frequencies = termFrequencies[index]
            let length = Double(max(lengths[index], 1))
            var score = 0.0
            var matched: [String] = []
            for term in terms {
                guard let frequency = frequencies[term], frequency > 0 else { continue }
                matched.append(term)
                let tf = Double(frequency)
                let denominator = tf + Self.k1 * (1 - Self.b + Self.b * length / max(averageLength, 1))
                score += inverseDocumentFrequency(term) * (tf * (Self.k1 + 1)) / denominator
            }
            if score > 0 {
                results.append(ScoredSegment(segment: segment, score: score,
                                             matchedTerms: Array(Set(matched)).sorted()))
            }
        }
        results.sort {
            $0.score == $1.score
                ? $0.segment.charStart < $1.segment.charStart
                : $0.score > $1.score
        }
        return results
    }

    // MARK: - Tokenisation

    private static let stopwords: Set<String> = Set("""
        a an and are as at be by for from has have if in into is it its of on or that
        the their there this to was were which with will would shall may
        il lo la i gli le di del della dei delle e ed un una che per con non
        """.split(whereSeparator: \.isWhitespace).map(String.init))

    static func tokenize(_ text: String) -> [String] {
        text.lowercased()
            .split { !$0.isLetter && !$0.isNumber }
            .map(String.init)
            .filter { $0.count > 1 && !stopwords.contains($0) }
    }

    /// Query vocabulary for one field.
    ///
    /// Drawn from the field name, description, guidance and enum labels -- the
    /// researcher's own words. There is no hidden term expansion: what you
    /// write in the schema is what is searched for, so a field that retrieves
    /// badly is fixed by editing the schema.
    static func terms(for field: FieldSpec) -> [String] {
        let source = ([field.name.replacingOccurrences(of: "_", with: " "),
                       field.description, field.guidance] + field.choices)
            .joined(separator: " ")
        var seen: [String] = []
        for token in tokenize(source) where !seen.contains(token) {
            seen.append(token)
        }
        return seen
    }
}

enum Retrieval {

    /// Pick the segments to send to the model.
    ///
    /// - Parameters:
    ///   - maxCharacters: budget for the excerpt. Roughly four characters per
    ///     token, so 24k characters is about 6k tokens of document.
    ///   - alwaysIncludeFirstPage: cover pages carry the entity name, the
    ///     reporting date and the currency and scale conventions -- what most
    ///     schemas need, and what BM25 is worst at finding.
    /// - Returns: the chosen segments in document order, and the full ranking.
    static func select(document: SourceDocument,
                       fields: [FieldSpec],
                       maxCharacters: Int = 24_000,
                       minimumSegments: Int = 3,
                       alwaysIncludeFirstPage: Bool = true)
        -> (selected: [DocumentSegment], ranking: [ScoredSegment]) {

        guard !document.segments.isEmpty else { return ([], []) }
        if document.text.count <= maxCharacters {
            return (document.segments, [])
        }

        let ranker = SegmentRanker(document: document)
        var terms: [String] = []
        for field in fields {
            for term in SegmentRanker.terms(for: field) where !terms.contains(term) {
                terms.append(term)
            }
        }
        let ranking = terms.isEmpty ? [] : ranker.score(terms: terms)

        var chosen: [String: DocumentSegment] = [:]
        var budget = maxCharacters

        if alwaysIncludeFirstPage {
            for segment in document.segments(onPage: 1) where segment.text.count <= budget {
                chosen[segment.id] = segment
                budget -= segment.text.count
            }
        }
        for scored in ranking {
            guard chosen[scored.segment.id] == nil,
                  scored.segment.text.count <= budget else { continue }
            chosen[scored.segment.id] = scored.segment
            budget -= scored.segment.text.count
        }
        if chosen.count < minimumSegments {
            for segment in document.segments where chosen[segment.id] == nil {
                chosen[segment.id] = segment
                if chosen.count >= minimumSegments { break }
            }
        }

        return (chosen.values.sorted { $0.charStart < $1.charStart }, ranking)
    }
}
