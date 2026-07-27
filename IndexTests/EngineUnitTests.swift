//
//  EngineUnitTests.swift
//  IndexTests
//
//  Tests for the parts of the app that have no Python counterpart: JSON
//  recovery, CSV encoding, schema identity, and the pipeline's handling of a
//  misbehaving model.
//

import XCTest
@testable import Index

final class JSONRecoveryTests: XCTestCase {

    func testPlainJSON() throws {
        let (payload, method) = try JSONRecovery.parse("{\"fields\": {\"a\": 1}}")
        XCTAssertEqual(method, .direct)
        XCTAssertNotNil(payload["fields"])
    }

    func testFencedBlock() throws {
        let (payload, method) = try JSONRecovery.parse("```json\n{\"a\": 1}\n```")
        XCTAssertEqual(method, .fenced)
        XCTAssertEqual(payload["a"] as? Int, 1)
    }

    func testFencedBlockWithoutLanguageTag() throws {
        let (payload, _) = try JSONRecovery.parse("```\n{\"a\": 1}\n```")
        XCTAssertEqual(payload["a"] as? Int, 1)
    }

    func testPreamblePriose() throws {
        let (payload, method) = try JSONRecovery.parse(
            "Here is the extracted data:\n{\"a\": 1}\nLet me know if you need more."
        )
        XCTAssertEqual(method, .scan)
        XCTAssertEqual(payload["a"] as? Int, 1)
    }

    func testTrailingComma() throws {
        let (payload, method) = try JSONRecovery.parse("Result: {\"a\": 1, \"b\": 2,}")
        XCTAssertEqual(method, .repaired)
        XCTAssertEqual(payload["b"] as? Int, 2)
    }

    func testBracesInsideStringsAreNotCounted() throws {
        let (payload, _) = try JSONRecovery.parse(
            "Answer: {\"evidence\": \"the clause {a} applies\", \"value\": \"1\"}"
        )
        XCTAssertEqual(payload["evidence"] as? String, "the clause {a} applies")
    }

    func testTruncationDoesNotInventFields() throws {
        // The important one. A response cut short must come back short, not
        // come back complete with an empty entry that reads as "not stated".
        let (payload, method) = try JSONRecovery.parse(
            "{\"fields\": {\"a\": {\"value\": \"1\"}, \"b\": {\"value\": \"2\"}, \"c\": {\"val"
        )
        XCTAssertEqual(method, .closed)
        let fields = try XCTUnwrap(payload["fields"] as? [String: Any])
        XCTAssertNotNil(fields["a"])
        XCTAssertNotNil(fields["b"])
        XCTAssertNil(fields["c"], "a truncated entry must not be resurrected as an empty object")
    }

    func testEmptyResponseThrows() {
        XCTAssertThrowsError(try JSONRecovery.parse("   "))
    }

    func testProseWithNoJSONThrows() {
        XCTAssertThrowsError(try JSONRecovery.parse("I could not find the requested fields."))
    }

    func testBareArrayIsRejected() {
        // The contract is an object. Accepting a list would push the failure
        // downstream, where it is harder to explain.
        XCTAssertThrowsError(try JSONRecovery.parse("[1, 2, 3]"))
    }
}

final class SchemaTests: XCTestCase {

    func testHashIsStableAcrossInstances() {
        XCTAssertEqual(ExtractionSchema.starter.hash, ExtractionSchema.starter.hash)
    }

    func testHashChangesWhenMeaningChanges() {
        var changed = ExtractionSchema.starter
        changed.version += 1
        XCTAssertNotEqual(changed.hash, ExtractionSchema.starter.hash)
    }

    func testHashChangesWhenAFieldDescriptionChanges() {
        var changed = ExtractionSchema.starter
        changed.fields[0].description += " (revised)"
        XCTAssertNotEqual(changed.hash, ExtractionSchema.starter.hash)
    }

    func testStarterSchemaIsValid() {
        XCTAssertTrue(ExtractionSchema.starter.isValid,
                      ExtractionSchema.starter.problems.joined(separator: "; "))
    }

    func testJSONRoundTrip() throws {
        let data = try ExtractionSchema.starter.jsonData()
        let restored = try JSONDecoder().decode(ExtractionSchema.self, from: data)
        XCTAssertEqual(restored.hash, ExtractionSchema.starter.hash)
    }

    func testInvalidFieldNameIsReported() {
        let field = FieldSpec(name: "2bad")
        XCTAssertFalse(field.problems.isEmpty)
    }

    func testEnumWithoutChoicesIsReported() {
        let field = FieldSpec(name: "auditor", type: .enumeration)
        XCTAssertTrue(field.problems.contains { $0.contains("choice") })
    }

    func testDuplicateFieldNamesAreReported() {
        var schema = ExtractionSchema.starter
        schema.fields.append(schema.fields[0])
        XCTAssertTrue(schema.problems.contains { $0.contains("both called") })
    }

    func testDecodingToleratesMissingOptionalKeys() throws {
        let json = """
        {"name": "minimal", "fields": [{"name": "entity"}]}
        """
        let schema = try JSONDecoder().decode(ExtractionSchema.self, from: Data(json.utf8))
        XCTAssertEqual(schema.version, 1)
        XCTAssertEqual(schema.fields.first?.type, .string)
        XCTAssertEqual(schema.fields.first?.unit, "units")
    }
}

final class ExporterTests: XCTestCase {

    private func makeResult(status: CellStatus, value: String) -> DocumentResult {
        let parsed = ParsedValue(value: .text(value), raw: value, isValid: true)
        let span = SourceSpan(charStart: 10, charEnd: 20, page: 3, text: "quoted, \"text\"")
        let grounding = GroundingResult(grounded: true, method: .exact, ratio: 1,
                                        span: span, occurrences: 1, note: "")
        let field = FieldResult(name: "entity_name", status: status, parsed: parsed,
                                rawValue: value, evidence: "quoted, \"text\"",
                                grounding: grounding, reason: "", isAmbiguous: false)
        return DocumentResult(
            documentID: "abc", documentName: "report.pdf", sha256: "abc123",
            pageCount: 5, fields: ["entity_name": field],
            promptTokens: 10, completionTokens: 5, calls: 1, duration: 1.5,
            excerptCharacters: 100, excerptPages: [1], jsonRepairs: [], errors: [],
            startedAt: Date()
        )
    }

    private var schema: ExtractionSchema {
        ExtractionSchema(name: "t", fields: [FieldSpec(name: "entity_name")])
    }

    func testCSVQuotesFieldsContainingCommasAndQuotes() {
        let rows = Exporter.longRows(results: [makeResult(status: .extracted, value: "Alpha, Inc")],
                                     schema: schema)
        let csv = Exporter.csv(rows: rows)
        XCTAssertTrue(csv.contains("\"Alpha, Inc\""), "a comma must force quoting")
        XCTAssertTrue(csv.contains("\"\"text\"\""), "internal quotes must be doubled")
    }

    func testWideExportWithholdsUnacceptedValues() {
        let rows = Exporter.wideRows(results: [makeResult(status: .ungrounded, value: "Alpha")],
                                     schema: schema)
        let cells = Dictionary(uniqueKeysWithValues: rows[0])
        XCTAssertEqual(cells["entity_name"], "")
        XCTAssertEqual(cells["entity_name__status"], "ungrounded")
    }

    func testWideExportIncludesAcceptedValues() {
        let rows = Exporter.wideRows(results: [makeResult(status: .extracted, value: "Alpha")],
                                     schema: schema)
        let cells = Dictionary(uniqueKeysWithValues: rows[0])
        XCTAssertEqual(cells["entity_name"], "Alpha")
        XCTAssertEqual(cells["entity_name__page"], "3")
    }

    func testProvenanceExportKeepsRejectedCells() {
        let rows = Exporter.longRows(results: [makeResult(status: .unsupported, value: "Alpha")],
                                     schema: schema)
        XCTAssertEqual(rows.count, 1)
        let cells = Dictionary(uniqueKeysWithValues: rows[0])
        XCTAssertEqual(cells["status"], "unsupported")
        XCTAssertEqual(cells["accepted"], "0")
        XCTAssertEqual(cells["raw_value"], "Alpha")
    }

    func testJSONExportIsValid() throws {
        let data = try Exporter.json(results: [makeResult(status: .extracted, value: "Alpha")],
                                     schema: schema)
        let payload = try XCTUnwrap(
            JSONSerialization.jsonObject(with: data) as? [String: Any]
        )
        XCTAssertNotNil(payload["results"])
        XCTAssertNotNil(payload["schema"])
    }
}

final class StatusSemanticsTests: XCTestCase {

    func testOnlyExtractedCountsAsAccepted() {
        for status in CellStatus.allCases {
            XCTAssertEqual(status.isAccepted, status == .extracted, "\(status)")
        }
    }

    func testReviewStatusesAreTheWithheldOnes() {
        let review = CellStatus.allCases.filter(\.needsReview)
        XCTAssertEqual(Set(review), Set([.ungrounded, .unsupported, .invalid]))
    }

    func testEveryStatusExplainsItself() {
        for status in CellStatus.allCases {
            XCTAssertFalse(status.label.isEmpty, "\(status) has no label")
            XCTAssertFalse(status.explanation.isEmpty, "\(status) has no explanation")
        }
    }
}
