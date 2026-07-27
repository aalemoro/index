//
//  Extractor.swift
//  Index
//
//  The extraction pipeline: prompts, JSON recovery, typing, grounding, and the
//  value-support check.
//
//  One document goes in; one row of typed, cited values comes out, together
//  with the reason for every cell that is not there. A value is admitted to the
//  dataset only if it clears every stage. Everything else is kept with a status
//  explaining where it fell over, because the distribution of those statuses is
//  the diagnostic that tells you whether to trust the run.
//

import Foundation

// MARK: - Results

/// Why a cell is, or is not, in the dataset.
enum CellStatus: String, Codable, CaseIterable {
    case extracted    // typed, grounded, and supported by its quote
    case absent       // the model reported the field is not stated
    case ungrounded   // a value was given but its quote is not in the source
    case unsupported  // the quote is real but does not support the value
    case invalid      // the value does not parse as its declared type
    case missing      // the model omitted the field entirely
    case error        // the call itself failed

    var isAccepted: Bool { self == .extracted }

    var needsReview: Bool {
        self == .ungrounded || self == .unsupported || self == .invalid
    }

    var label: String {
        switch self {
        case .extracted: return "Extracted"
        case .absent: return "Not stated"
        case .ungrounded: return "Evidence not found"
        case .unsupported: return "Value not in evidence"
        case .invalid: return "Could not be read"
        case .missing: return "Not returned"
        case .error: return "Failed"
        }
    }

    /// What a user should do about it, in one line.
    var explanation: String {
        switch self {
        case .extracted:
            return "The value was found, and the passage it came from exists in this document."
        case .absent:
            return "The model reported that this document does not state the field. "
                 + "That is a legitimate answer, not a failure."
        case .ungrounded:
            return "The model gave a value but quoted a passage that is not in this document. "
                 + "The value has been withheld."
        case .unsupported:
            return "The quoted passage is real, but the reported value cannot be read from it. "
                 + "This usually means a transposed digit or the wrong column."
        case .invalid:
            return "The value did not parse as the type this field declares."
        case .missing:
            return "The model's answer for this field was incomplete, most often because the "
                 + "response was cut short. Raising the token limit usually fixes it."
        case .error:
            return "The request to the model failed."
        }
    }
}

/// One cell of the output table, with its provenance.
struct FieldResult: Identifiable, Hashable {
    let name: String
    let status: CellStatus
    let parsed: ParsedValue?
    let rawValue: String
    let evidence: String
    let grounding: GroundingResult?
    let reason: String
    let isAmbiguous: Bool

    var id: String { name }
    var isAccepted: Bool { status.isAccepted }
    var page: Int? { grounding?.span?.page }
    var span: Range<Int>? {
        guard let span = grounding?.span else { return nil }
        return span.charStart..<span.charEnd
    }
    var displayValue: String { isAccepted ? (parsed?.display ?? "") : "" }

    func citation(documentName: String) -> String {
        grounding?.span?.citation(documentName: documentName)
            ?? "\(documentName) (no citation: \(status.rawValue))"
    }
}

/// Everything produced for one document.
struct DocumentResult: Identifiable {
    let documentID: String
    let documentName: String
    let sha256: String
    let pageCount: Int
    var fields: [String: FieldResult]
    var promptTokens: Int
    var completionTokens: Int
    var calls: Int
    var duration: TimeInterval
    var excerptCharacters: Int
    var excerptPages: [Int]
    var jsonRepairs: [String]
    var errors: [String]
    let startedAt: Date

    var id: String { sha256 }
    var acceptedCount: Int { fields.values.filter(\.isAccepted).count }
    var reviewCount: Int { fields.values.filter { $0.status.needsReview }.count }

    func statusCounts() -> [CellStatus: Int] {
        Dictionary(fields.values.map { ($0.status, 1) }, uniquingKeysWith: +)
    }
}

/// Knobs that affect the output, all recorded in the manifest.
struct ExtractionSettings: Codable, Hashable {
    var maxExcerptCharacters: Int = 24_000
    var fieldsPerCall: Int = 8
    var minimumGroundingRatio: Double = Grounder.defaultMinimumRatio
    var requireGrounding: Bool = true
    var requireValueSupport: Bool = true

    enum CodingKeys: String, CodingKey {
        case maxExcerptCharacters = "max_excerpt_chars"
        case fieldsPerCall = "fields_per_call"
        case minimumGroundingRatio = "min_grounding_ratio"
        case requireGrounding = "require_grounding"
        case requireValueSupport = "require_value_support"
    }
}

// MARK: - Prompts

enum Prompts {

    /// Delimiters the excerpt is wrapped in. The model is told to quote only
    /// from between them.
    static let documentOpen = "<<<BEGIN DOCUMENT EXCERPT"
    static let documentClose = "END DOCUMENT EXCERPT>>>"

    /// Two decisions here are what make the output auditable rather than merely
    /// plausible.
    ///
    /// **The model copies, it does not compute.** Every value is requested as a
    /// verbatim string. Unit conversion, sign handling and date normalisation
    /// happen afterwards in `ValueParser`, in code that can be tested. A model
    /// asked to convert billions to millions will sometimes get it wrong, and
    /// when it does there is no way to tell from the output. A model asked to
    /// copy a string either copied it or did not, and the grounder can check.
    ///
    /// **Absence is a first-class answer.** Pipelines that make "not stated"
    /// hard to express produce datasets whose missing values have quietly been
    /// replaced by the model's prior, which is the worst kind of measurement
    /// error: it correlates with document characteristics.
    static let system = """
    You are a research assistant extracting structured data from financial and \
    regulatory documents for an academic study. Your output is a measurement, and \
    it will be checked against the source text automatically.

    Follow these rules exactly.

    1. COPY, DO NOT COMPUTE. Report every value exactly as it is written in the \
    document, including its currency symbol, thousands separators, scale word \
    ("million", "bn"), percent sign and any parentheses. Do not convert units, do \
    not rescale, do not do arithmetic, do not reformat dates. Downstream code \
    handles all of that.

    2. QUOTE YOUR SOURCE. For every value, return an "evidence" string: a \
    contiguous, verbatim passage copied character-for-character from the excerpt \
    between the document markers. It must be long enough to identify the value \
    unambiguously - normally the full sentence or table row containing it - and it \
    must contain the value itself. Do not paraphrase, do not join two separate \
    passages, do not add ellipses, do not fix the document's typography.

    3. IF IT IS NOT THERE, SAY SO. When the excerpt does not state a field, set \
    "found" to false, "value" to null and "evidence" to an empty string. This is a \
    correct and useful answer. Never guess from context, never infer from a \
    related figure, never carry a value over from another field, and never use \
    knowledge from outside the excerpt. A missing value costs the study nothing; \
    an invented one corrupts it.

    4. PREFER THE MOST SPECIFIC MATCH. When several passages could support a \
    field, choose the one that matches the field's description most precisely. \
    Prefer consolidated over parent-only figures, the current reporting period \
    over comparatives, and audited over pro-forma, unless the field says otherwise.

    5. RETURN ONLY JSON. One object, matching the requested structure, with no \
    commentary before or after it.
    """

    static func userPrompt(schema: ExtractionSchema,
                           fields: [FieldSpec],
                           segments: [DocumentSegment],
                           documentName: String) -> String {
        var parts: [String] = []

        let instructions = schema.instructions.trimmingCharacters(in: .whitespacesAndNewlines)
        if !instructions.isEmpty {
            parts.append("STUDY CONTEXT\n" + instructions)
        }

        let definitions = fields.map { field -> String in
            var lines = ["- \"\(field.name)\""]
            if !field.description.isEmpty {
                lines.append("    what it is: \(field.description.trimmingCharacters(in: .whitespacesAndNewlines))")
            }
            lines.append("    expected form: \(field.typeHint)")
            if !field.guidance.isEmpty {
                lines.append("    how to choose: \(field.guidance.trimmingCharacters(in: .whitespacesAndNewlines))")
            }
            if !field.examples.isEmpty {
                let rendered = field.examples.prefix(3).map { "\"\($0)\"" }.joined(separator: "; ")
                lines.append("    examples of correct values: \(rendered)")
            }
            if field.required {
                lines.append("    this field is expected to be present in every document")
            }
            return lines.joined(separator: "\n")
        }
        parts.append("FIELDS TO EXTRACT\n" + definitions.joined(separator: "\n"))

        let body = segments
            .map { "[page \($0.page)]\n\($0.text.trimmingCharacters(in: .whitespacesAndNewlines))" }
            .joined(separator: "\n\n")
        parts.append("\(documentOpen) from \(documentName)\n\(body)\n\(documentClose)")

        let names = fields.map { "'\($0.name)'" }.joined(separator: ", ")
        parts.append("""
        Return one JSON object of the form {"fields": {"<field name>": {"value": \
        <string or null>, "evidence": "<verbatim passage>", "found": <true or false>}}} \
        with exactly these keys: \(names).
        """)

        return parts.joined(separator: "\n\n")
    }

    /// JSON Schema for constrained decoding.
    ///
    /// `value` is a nullable string for every field except enums, in keeping
    /// with the copy-do-not-compute rule: the model's job is transcription and
    /// the type system is applied afterwards, where it can be tested. Enums are
    /// the exception because constraining the decoder to the permitted labels
    /// removes a whole class of error at no cost.
    static func jsonSchema(for fields: [FieldSpec]) -> [String: Any] {
        var properties: [String: Any] = [:]
        for field in fields {
            let valueSchema: [String: Any]
            if field.type == .enumeration {
                // Annotated because this is a heterogeneous *array* literal:
                // one element mixes String and [String], the other does not, so
                // inference falls back to [Any] and warns.
                let stringChoice: [String: Any] = ["type": "string", "enum": field.choices]
                let nullChoice: [String: Any] = ["type": "null"]
                let branches: [[String: Any]] = [stringChoice, nullChoice]
                valueSchema = [
                    "anyOf": branches,
                    "description": "enum; one of \(field.choices)",
                ]
            } else {
                valueSchema = [
                    "type": ["string", "null"],
                    "description": "\(field.type.rawValue); copied verbatim from the document. "
                        + field.description,
                ]
            }
            // Each nested literal is annotated. Left to inference, a
            // deeply nested heterogeneous dictionary literal is both a warning
            // and a genuine risk of "expression too complex to type-check".
            let evidenceSchema: [String: Any] = [
                "type": "string",
                "description": "verbatim contiguous passage from the excerpt that "
                    + "states this value; empty when not found",
            ]
            let foundSchema: [String: Any] = [
                "type": "boolean",
                "description": "false when the excerpt does not state this field",
            ]
            let entryProperties: [String: Any] = [
                "value": valueSchema,
                "evidence": evidenceSchema,
                "found": foundSchema,
            ]
            let entrySchema: [String: Any] = [
                "type": "object",
                "properties": entryProperties,
                "required": ["value", "evidence", "found"],
                "additionalProperties": false,
            ]
            properties[field.name] = entrySchema
        }

        let fieldsSchema: [String: Any] = [
            "type": "object",
            "properties": properties,
            "required": fields.map(\.name),
            "additionalProperties": false,
        ]
        let root: [String: Any] = [
            "type": "object",
            "properties": ["fields": fieldsSchema],
            "required": ["fields"],
            "additionalProperties": false,
        ]
        return root
    }
}

// MARK: - Pipeline

/// Runs a schema over documents with a given client.
struct Extractor {

    let schema: ExtractionSchema
    let client: ModelClient
    let settings: ExtractionSettings

    init(schema: ExtractionSchema, client: ModelClient, settings: ExtractionSettings = .init()) {
        self.schema = schema
        self.client = client
        self.settings = settings
    }

    /// Extract every schema field from one document.
    func extract(_ document: SourceDocument,
                 progress: (@Sendable (String) -> Void)? = nil) async -> DocumentResult {
        let started = Date()
        var result = DocumentResult(
            documentID: document.documentID,
            documentName: document.name,
            sha256: document.sha256,
            pageCount: document.pageCount,
            fields: [:],
            promptTokens: 0, completionTokens: 0, calls: 0, duration: 0,
            excerptCharacters: 0, excerptPages: [], jsonRepairs: [], errors: [],
            startedAt: started
        )

        let grounder = Grounder(document: document,
                                minimumRatio: settings.minimumGroundingRatio)
        var pages = Set<Int>()

        for batch in batches() {
            if Task.isCancelled { break }
            progress?("Reading \(document.name) for \(batch.map(\.name).joined(separator: ", "))")

            let (segments, _) = Retrieval.select(document: document, fields: batch,
                                                 maxCharacters: settings.maxExcerptCharacters)
            result.excerptCharacters += segments.reduce(0) { $0 + $1.text.count }
            pages.formUnion(segments.map(\.page))

            do {
                let completion = try await client.complete(
                    system: Prompts.system,
                    user: Prompts.userPrompt(schema: schema, fields: batch,
                                             segments: segments, documentName: document.name),
                    fields: batch
                )
                result.calls += 1
                result.promptTokens += completion.promptTokens
                result.completionTokens += completion.completionTokens
                if completion.wasTruncated {
                    result.errors.append("The response hit the token limit. Raise the token "
                                         + "limit or lower the fields-per-request setting.")
                }

                let (payload, method) = try JSONRecovery.parse(completion.text)
                if method != .direct { result.jsonRepairs.append(method.rawValue) }

                let entries = (payload["fields"] as? [String: Any]) ?? payload
                let hint = segments.first.map { $0.charStart..<(segments.last?.charEnd ?? $0.charEnd) }
                for field in batch {
                    result.fields[field.name] = resolve(field: field,
                                                        entry: entries[field.name],
                                                        grounder: grounder,
                                                        hintSpan: hint)
                }
            } catch {
                let message = error.localizedDescription
                result.errors.append(message)
                for field in batch {
                    result.fields[field.name] = FieldResult(
                        name: field.name, status: .error, parsed: nil, rawValue: "",
                        evidence: "", grounding: nil, reason: message, isAmbiguous: false
                    )
                }
            }
        }

        result.excerptPages = pages.sorted()
        result.duration = Date().timeIntervalSince(started)
        return result
    }

    /// Split fields into per-call groups.
    ///
    /// Batching matters for accuracy, not just cost: retrieval runs per batch,
    /// so a batch of related fields gets an excerpt targeted at them, while one
    /// enormous call gets an excerpt that compromises between every field.
    private func batches() -> [[FieldSpec]] {
        let size = max(1, settings.fieldsPerCall)
        return stride(from: 0, to: schema.fields.count, by: size).map {
            Array(schema.fields[$0..<min($0 + size, schema.fields.count)])
        }
    }

    private func resolve(field: FieldSpec,
                         entry: Any?,
                         grounder: Grounder,
                         hintSpan: Range<Int>?) -> FieldResult {

        func result(_ status: CellStatus,
                    parsed: ParsedValue? = nil,
                    raw: String = "",
                    evidence: String = "",
                    grounding: GroundingResult? = nil,
                    reason: String = "",
                    ambiguous: Bool = false) -> FieldResult {
            FieldResult(name: field.name, status: status, parsed: parsed, rawValue: raw,
                        evidence: evidence, grounding: grounding, reason: reason,
                        isAmbiguous: ambiguous)
        }

        guard let entry else {
            return result(.missing, reason: "The model did not return this field.")
        }

        var dictionary = entry as? [String: Any]
        if dictionary == nil {
            // Some models flatten to {"field": "value"}. Accept it, but then
            // there is no evidence, so it can never be grounded.
            dictionary = ["value": entry, "evidence": "", "found": true]
        }
        guard let payload = dictionary else {
            return result(.missing, reason: "The model did not return this field.")
        }

        // An entry with none of the expected keys is a truncation artefact, not
        // an answer. Reporting it as "not stated" would manufacture an
        // observation -- and a fabricated absence is the most dangerous kind,
        // because nothing about it looks wrong.
        guard payload["value"] != nil || payload["evidence"] != nil || payload["found"] != nil else {
            return result(.missing, reason: CellStatus.missing.explanation)
        }

        let evidence = payload["evidence"] as? String ?? ""
        let rawValue: String? = {
            if let text = payload["value"] as? String { return text }
            if let number = payload["value"] as? NSNumber { return number.stringValue }
            return nil
        }()
        let found = payload["found"] as? Bool ?? (rawValue != nil)

        guard found, let raw = rawValue,
              !["", "null", "N/A", "n/a"].contains(raw.trimmingCharacters(in: .whitespaces)) else {
            return result(.absent, evidence: evidence,
                          reason: "Not stated in the part of the document that was read.")
        }

        let parsed = ValueParser.coerce(raw, field: field)
        guard parsed.isValid else {
            return result(.invalid, raw: raw, evidence: evidence, reason: parsed.error)
        }

        let grounding = grounder.ground(evidence, hintSpan: hintSpan)
        guard grounding.grounded else {
            if settings.requireGrounding {
                return result(.ungrounded, raw: raw, evidence: evidence, grounding: grounding,
                              reason: grounding.note.isEmpty
                                  ? "The quoted passage is not in this document."
                                  : grounding.note,
                              ambiguous: parsed.isAmbiguous)
            }
            return result(.extracted, parsed: parsed, raw: raw, evidence: evidence,
                          grounding: grounding,
                          reason: "Grounding was not enforced for this run.",
                          ambiguous: true)
        }

        // The span found in the source is preferred over the model's own
        // transcription: if the two differ, the source is what the document
        // says, and checking against the model's copy would let a mistranscribed
        // quote validate a mistranscribed value.
        let sourceText = grounding.span?.text ?? evidence
        let (supported, why) = ValueParser.supports(parsed, evidence: sourceText, field: field)

        if !supported {
            guard !settings.requireValueSupport else {
                return result(.unsupported, raw: raw, evidence: evidence, grounding: grounding,
                              reason: why, ambiguous: parsed.isAmbiguous)
            }
            return result(.extracted, parsed: parsed, raw: raw, evidence: evidence,
                          grounding: grounding,
                          reason: "Value support check failed but was not enforced: \(why)",
                          ambiguous: true)
        }

        // A non-empty reason here means the value is supported only under an
        // assumed scale: accepted, but flagged rather than passed silently.
        return result(.extracted, parsed: parsed, raw: raw, evidence: evidence,
                      grounding: grounding, reason: why,
                      ambiguous: parsed.isAmbiguous || grounding.isAmbiguous || !why.isEmpty)
    }
}
