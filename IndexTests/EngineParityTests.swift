//
//  EngineParityTests.swift
//  IndexTests
//
//  The Swift engine must agree with the Python reference.
//
//  Index exists in two implementations: a Python package used for batch runs
//  and replication packages, and this native engine used by the macOS app. They
//  are supposed to be the same instrument. Nothing enforces that except these
//  tests, which replay a battery of awkward inputs -- European separators,
//  accounting negatives, ligatures, hyphenated line breaks, near-miss quotes --
//  through the Swift engine and compare against answers generated from the
//  Python one by scripts/generate_fixtures.py.
//
//  A failure here means the two have drifted. Fix whichever is wrong, then
//  regenerate the fixtures.
//

import XCTest
@testable import Index

final class NormalisationParityTests: XCTestCase {

    func testNormalisationMatchesReference() {
        for fixture in GoldenFixtures.normalisation {
            let actual = TextNormalizer.normalize(fixture.input).text
            XCTAssertEqual(actual, fixture.expected,
                           "normalising \(debug(fixture.input))")
        }
    }

    func testOffsetMapRecoversTheSameSourceSubstring() {
        for fixture in GoldenFixtures.spans {
            let normalized = TextNormalizer.normalize(fixture.source)
            let characters = normalized.characters
            let needle = Array(fixture.needle)
            guard let start = indexOf(needle, in: characters) else {
                XCTFail("needle \(debug(fixture.needle)) not found in normalised source")
                continue
            }
            let range = normalized.toSourceSpan(start: start, end: start + needle.count)
            let source = Array(fixture.source)
            let recovered = String(source[range.lowerBound..<range.upperBound])
            XCTAssertEqual(recovered, fixture.expected,
                           "span for \(debug(fixture.needle)) in \(debug(fixture.source))")
        }
    }

    func testNormalisationIsIdempotent() {
        for fixture in GoldenFixtures.normalisation {
            let once = TextNormalizer.normalize(fixture.input).text
            XCTAssertEqual(TextNormalizer.normalize(once).text, once,
                           "normalising twice changed \(debug(fixture.input))")
        }
    }

    func testOffsetMapIsTheSameLengthAsTheText() {
        for fixture in GoldenFixtures.normalisation {
            let normalized = TextNormalizer.normalize(fixture.input)
            XCTAssertEqual(normalized.offsets.count, normalized.characters.count)
        }
    }

    func testOffsetsAreMonotonic() {
        for fixture in GoldenFixtures.normalisation {
            let offsets = TextNormalizer.normalize(fixture.input).offsets
            XCTAssertEqual(offsets, offsets.sorted(),
                           "offsets went backwards for \(debug(fixture.input))")
        }
    }
}

final class ValueParsingParityTests: XCTestCase {

    func testNumbersMatchReference() {
        for fixture in GoldenFixtures.numbers {
            let parsed: ParsedValue
            if fixture.unit == "percent" {
                parsed = ValueParser.parseNumber(fixture.raw, unit: "units",
                                                 allowPercent: true,
                                                 defaultScale: fixture.defaultScale)
            } else {
                parsed = ValueParser.parseNumber(fixture.raw, unit: fixture.unit,
                                                 allowPercent: false,
                                                 defaultScale: fixture.defaultScale)
            }

            XCTAssertEqual(parsed.isValid, fixture.isValid,
                           "validity of \(debug(fixture.raw))")
            guard fixture.isValid, let value = parsed.doubleValue else { continue }
            XCTAssertEqual(value, fixture.value,
                           accuracy: max(abs(fixture.value) * 1e-9, 1e-9),
                           "value of \(debug(fixture.raw)) in \(fixture.unit)")
            XCTAssertEqual(parsed.isAmbiguous, fixture.isAmbiguous,
                           "ambiguity flag for \(debug(fixture.raw))")
        }
    }

    func testDatesMatchReference() {
        for fixture in GoldenFixtures.dates {
            let parsed = ValueParser.parseDate(fixture.raw, dayFirst: fixture.dayFirst)
            XCTAssertEqual(parsed.isValid, fixture.isValid,
                           "validity of \(debug(fixture.raw))")
            guard fixture.isValid, case .date(let iso)? = parsed.value else { continue }
            XCTAssertEqual(iso, fixture.iso, "parsing \(debug(fixture.raw))")
            XCTAssertEqual(parsed.isAmbiguous, fixture.isAmbiguous,
                           "ambiguity flag for \(debug(fixture.raw))")
        }
    }

    func testEvidenceSupportMatchesReference() {
        for fixture in GoldenFixtures.support {
            guard let type = FieldType(rawValue: fixture.type) else {
                XCTFail("unknown field type \(fixture.type)")
                continue
            }
            let field = FieldSpec(name: "x", type: type,
                                  unit: fixture.unit,
                                  sourceScale: fixture.sourceScale)
            let parsed = ValueParser.coerce(fixture.value, field: field)
            let (supported, reason) = ValueParser.supports(parsed,
                                                           evidence: fixture.evidence,
                                                           field: field)
            XCTAssertEqual(supported, fixture.supported,
                           "support for \(debug(fixture.value)) given \(debug(fixture.evidence))")
            XCTAssertEqual(!reason.isEmpty && supported, fixture.hasCaveat,
                           "caveat for \(debug(fixture.value))")
        }
    }

    func testTransposedDigitsAreRejected() {
        // Called out separately because it is the check that justifies the
        // whole value-support stage: the quote is real, the number is not.
        let field = FieldSpec(name: "total_assets", type: .currency, unit: "millions")
        let parsed = ValueParser.coerce("EUR 48.126,4 million", field: field)
        let (supported, reason) = ValueParser.supports(
            parsed,
            evidence: "Total assets amounted to EUR 48.216,4 million at year end",
            field: field
        )
        XCTAssertFalse(supported)
        XCTAssertTrue(reason.contains("48216"), "reason should name the figure actually present")
    }
}

final class SequenceSimilarityParityTests: XCTestCase {

    func testRatioMatchesDifflib() {
        for fixture in GoldenFixtures.similarity {
            let actual = SequenceSimilarity.ratio(Array(fixture.a), Array(fixture.b))
            XCTAssertEqual(actual, fixture.ratio, accuracy: 1e-12,
                           "ratio of \(debug(fixture.a)) and \(debug(fixture.b))")
        }
    }

    func testRatioIsSymmetricForIdenticalInputs() {
        let text = Array("total assets of the group")
        XCTAssertEqual(SequenceSimilarity.ratio(text, text), 1.0, accuracy: 1e-12)
    }

    func testEmptyInputs() {
        XCTAssertEqual(SequenceSimilarity.ratio([], []), 1.0, accuracy: 1e-12)
        XCTAssertEqual(SequenceSimilarity.ratio(Array("abc"), []), 0.0, accuracy: 1e-12)
    }
}

final class GroundingParityTests: XCTestCase {

    private func makeGrounder(minimumRatio: Double = Grounder.defaultMinimumRatio) -> Grounder {
        let document = GoldenFixtures.groundingDocument
        return Grounder(normalized: TextNormalizer.normalize(document),
                        sourceText: document,
                        minimumRatio: minimumRatio,
                        pageForOffset: { _ in 1 })
    }

    func testGroundingMatchesReference() {
        let grounder = makeGrounder()
        for fixture in GoldenFixtures.grounding {
            let result = grounder.ground(fixture.quote)
            XCTAssertEqual(result.grounded, fixture.grounded,
                           "grounded flag for \(debug(fixture.quote))")
            XCTAssertEqual(result.method.rawValue, fixture.method,
                           "method for \(debug(fixture.quote))")
            XCTAssertEqual(result.ratio, fixture.ratio, accuracy: 1e-9,
                           "ratio for \(debug(fixture.quote))")
            XCTAssertEqual(result.span?.text ?? "", fixture.sourceText,
                           "source text for \(debug(fixture.quote))")
        }
    }

    func testSpansPointIntoTheDocument() {
        let document = Array(GoldenFixtures.groundingDocument)
        let grounder = makeGrounder()
        for fixture in GoldenFixtures.grounding where fixture.grounded {
            guard let span = grounder.ground(fixture.quote).span else {
                XCTFail("no span for \(debug(fixture.quote))")
                continue
            }
            XCTAssertGreaterThanOrEqual(span.charStart, 0)
            XCTAssertLessThanOrEqual(span.charEnd, document.count)
            XCTAssertEqual(String(document[span.charStart..<span.charEnd]), span.text)
        }
    }

    func testGroundingIsDeterministic() {
        let grounder = makeGrounder()
        for fixture in GoldenFixtures.grounding {
            let first = grounder.ground(fixture.quote)
            let second = grounder.ground(fixture.quote)
            XCTAssertEqual(first.span?.charStart, second.span?.charStart)
            XCTAssertEqual(first.ratio, second.ratio)
        }
    }

    func testGenuineQuotesSeparateFromFabricatedOnes() {
        // The threshold has to sit in open space, not on top of the data.
        let grounder = makeGrounder()
        let genuine = GoldenFixtures.grounding
            .filter { $0.grounded }
            .map { grounder.ground($0.quote).ratio }
        let fabricated = GoldenFixtures.grounding
            .filter { !$0.grounded && $0.method == "none" && $0.ratio > 0 }
            .map { grounder.ground($0.quote).ratio }

        guard let worstGenuine = genuine.min(), let bestFabricated = fabricated.max() else {
            return XCTFail("fixtures should contain both kinds of quote")
        }
        XCTAssertGreaterThan(worstGenuine, Grounder.defaultMinimumRatio)
        XCTAssertLessThan(bestFabricated, Grounder.defaultMinimumRatio)
        XCTAssertGreaterThan(worstGenuine - bestFabricated, 0.2,
                             "the threshold is sitting too close to the data")
    }

    func testShortQuotesAreRefusedEvenWhenPresent() {
        let result = makeGrounder().ground("the Group")
        XCTAssertFalse(result.grounded)
        XCTAssertEqual(result.method, .tooShort)
    }

    func testThresholdCanBeTightened() {
        let strict = makeGrounder(minimumRatio: 0.999)
        let loose = makeGrounder()
        let quote = "Deloitte LLP has been engaged as the independent auditor of the Group"
        XCTAssertTrue(loose.ground(quote).grounded)
        XCTAssertFalse(strict.ground(quote).grounded)
    }
}

final class RetrievalParityTests: XCTestCase {

    func testBM25ParametersMatchReference() {
        XCTAssertEqual(SegmentRanker.k1, GoldenFixtures.bm25K1, accuracy: 1e-12)
        XCTAssertEqual(SegmentRanker.b, GoldenFixtures.bm25B, accuracy: 1e-12)
    }
}

// MARK: - Helpers

/// Render a string with its non-printing characters visible, so a failure
/// message about a ligature or a soft hyphen is actually readable.
private func debug(_ value: String) -> String {
    var out = "\""
    for character in value {
        switch character {
        case "\n": out += "\\n"
        case "\t": out += "\\t"
        case "\r": out += "\\r"
        default:
            if let scalar = character.unicodeScalars.first,
               character.unicodeScalars.count == 1,
               scalar.value < 32 || scalar.value > 126 {
                out += String(format: "\\u{%04X}", scalar.value)
            } else {
                out.append(character)
            }
        }
    }
    return out + "\""
}

private func indexOf(_ needle: [Character], in haystack: [Character]) -> Int? {
    guard !needle.isEmpty, needle.count <= haystack.count else { return nil }
    for start in 0...(haystack.count - needle.count) {
        var matched = true
        for offset in 0..<needle.count where haystack[start + offset] != needle[offset] {
            matched = false
            break
        }
        if matched { return start }
    }
    return nil
}
