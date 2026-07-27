//
//  ExtractionSchema.swift
//  Index
//
//  What to pull out of a document, and how to read it.
//
//  Wire-compatible with the Python reference's schema files. The app reads and
//  writes JSON; the `index` command-line tool accepts JSON and YAML, so a
//  schema written here can be handed straight to a batch run, and a schema
//  written for a batch run opens here.
//
//  The schema is deliberately not a prompt. A prompt is a paragraph whose
//  meaning drifts when you reword it; a schema is a typed contract whose hash
//  goes into the run manifest, so "which definition of leverage did the
//  February run use?" has an answer.
//

import CryptoKit
import Foundation

enum FieldType: String, Codable, CaseIterable, Identifiable {
    case string
    case number
    case integer
    case currency
    case percent
    case date
    case boolean
    case enumeration = "enum"

    var id: String { rawValue }

    var label: String {
        switch self {
        case .string: return "Text"
        case .number: return "Number"
        case .integer: return "Integer"
        case .currency: return "Currency"
        case .percent: return "Percentage"
        case .date: return "Date"
        case .boolean: return "Yes / no"
        case .enumeration: return "One of a list"
        }
    }

    var isNumeric: Bool {
        self == .number || self == .integer || self == .currency || self == .percent
    }

    var symbolName: String {
        switch self {
        case .string: return "textformat"
        case .number, .integer: return "number"
        case .currency: return "eurosign.circle"
        case .percent: return "percent"
        case .date: return "calendar"
        case .boolean: return "checkmark.circle"
        case .enumeration: return "list.bullet"
        }
    }
}

/// One column of the resulting dataset.
struct FieldSpec: Codable, Identifiable, Hashable {
    var name: String
    var type: FieldType
    /// What this field means, in the researcher's own words. Shown to the model
    /// verbatim, so it should read like an instruction to a research assistant.
    var description: String
    /// Disambiguation rules: which figure to prefer, what to ignore.
    var guidance: String
    /// When true, a document with no value is a failure rather than an absence.
    var required: Bool
    /// Unit the value should be expressed in.
    var unit: String
    /// Scale the documents state this field in when the figure carries no scale
    /// word of its own. An inline scale word always takes precedence.
    var sourceScale: String
    var choices: [String]
    /// Read ambiguous numeric dates as day-first (European) rather than US.
    var dayFirst: Bool
    /// Tolerance for numeric comparison. Tight by design: it exists to absorb
    /// floating-point error, not disagreement. At 0.5%, a filing reporting
    /// 48,216.4 would accept a model answer of 48,126.4.
    var relativeTolerance: Double
    var absoluteTolerance: Double
    var examples: [String]

    var id: String { name }

    init(name: String,
         type: FieldType = .string,
         description: String = "",
         guidance: String = "",
         required: Bool = false,
         unit: String = "units",
         sourceScale: String = "",
         choices: [String] = [],
         dayFirst: Bool = true,
         relativeTolerance: Double = 1e-6,
         absoluteTolerance: Double = 0,
         examples: [String] = []) {
        self.name = name
        self.type = type
        self.description = description
        self.guidance = guidance
        self.required = required
        self.unit = unit
        self.sourceScale = sourceScale
        self.choices = choices
        self.dayFirst = dayFirst
        self.relativeTolerance = relativeTolerance
        self.absoluteTolerance = absoluteTolerance
        self.examples = examples
    }

    enum CodingKeys: String, CodingKey {
        case name, type, description, guidance, required, unit, choices, examples
        case sourceScale = "source_scale"
        case dayFirst = "dayfirst"
        case relativeTolerance = "rel_tolerance"
        case absoluteTolerance = "abs_tolerance"
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        name = try container.decode(String.self, forKey: .name)
        type = try container.decodeIfPresent(FieldType.self, forKey: .type) ?? .string
        description = try container.decodeIfPresent(String.self, forKey: .description) ?? ""
        guidance = try container.decodeIfPresent(String.self, forKey: .guidance) ?? ""
        required = try container.decodeIfPresent(Bool.self, forKey: .required) ?? false
        unit = try container.decodeIfPresent(String.self, forKey: .unit) ?? "units"
        sourceScale = try container.decodeIfPresent(String.self, forKey: .sourceScale) ?? ""
        choices = try container.decodeIfPresent([String].self, forKey: .choices) ?? []
        dayFirst = try container.decodeIfPresent(Bool.self, forKey: .dayFirst) ?? true
        relativeTolerance = try container.decodeIfPresent(Double.self, forKey: .relativeTolerance) ?? 1e-6
        absoluteTolerance = try container.decodeIfPresent(Double.self, forKey: .absoluteTolerance) ?? 0
        examples = try container.decodeIfPresent([String].self, forKey: .examples) ?? []
    }

    /// Validation errors, in the order a user would want to fix them.
    var problems: [String] {
        var found: [String] = []
        if name.trimmingCharacters(in: .whitespaces).isEmpty {
            found.append("The field needs a name.")
        } else if !ExtractionSchema.isIdentifier(name) {
            found.append("'\(name)' is not a valid column name. Use letters, digits and "
                         + "underscores, not starting with a digit.")
        }
        if type == .enumeration && choices.isEmpty {
            found.append("A one-of-a-list field needs at least one choice.")
        }
        if type != .enumeration && !choices.isEmpty {
            found.append("Only a one-of-a-list field can have choices.")
        }
        if ValueParser.unitFactors[unit.lowercased()] == nil {
            found.append("'\(unit)' is not a unit Index knows about.")
        }
        if !sourceScale.isEmpty && ValueParser.unitFactors[sourceScale.lowercased()] == nil {
            found.append("'\(sourceScale)' is not a scale Index knows about.")
        }
        return found
    }

    /// One-line description of the expected output format, for the prompt.
    var typeHint: String {
        switch type {
        case .enumeration:
            return "exactly one of: " + choices.map { "'\($0)'" }.joined(separator: ", ")
        case .date:
            return "a date; copy it as written (numeric dates are read "
                + (dayFirst ? "day/month/year" : "month/day/year") + ")"
        case .number, .currency, .integer:
            let suffix = (unit == "units" || unit == "ones") ? "" : ", in \(unit)"
            return "a number\(suffix); copy the figure as written including its scale word"
        case .percent:
            return "a percentage; copy it as written including the % sign"
        case .boolean:
            return "true or false"
        case .string:
            return "a short verbatim string from the document"
        }
    }
}

/// A named, versioned set of fields.
struct ExtractionSchema: Codable, Identifiable, Hashable {
    var name: String
    var version: Int
    var description: String
    /// Corpus-level context prepended to every prompt.
    var instructions: String
    var fields: [FieldSpec]

    var id: String { "\(name)-v\(version)" }

    init(name: String = "new_study",
         version: Int = 1,
         description: String = "",
         instructions: String = "",
         fields: [FieldSpec] = []) {
        self.name = name
        self.version = version
        self.description = description
        self.instructions = instructions
        self.fields = fields
    }

    enum CodingKeys: String, CodingKey {
        case name, version, description, instructions, fields
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        name = try container.decode(String.self, forKey: .name)
        version = try container.decodeIfPresent(Int.self, forKey: .version) ?? 1
        description = try container.decodeIfPresent(String.self, forKey: .description) ?? ""
        instructions = try container.decodeIfPresent(String.self, forKey: .instructions) ?? ""
        fields = try container.decode([FieldSpec].self, forKey: .fields)
    }

    var fieldNames: [String] { fields.map(\.name) }

    func field(named name: String) -> FieldSpec? {
        fields.first { $0.name == name }
    }

    var problems: [String] {
        var found = fields.flatMap(\.problems)
        if fields.isEmpty { found.append("A schema needs at least one field.") }
        let duplicates = Dictionary(grouping: fields, by: \.name)
            .filter { $1.count > 1 }.keys.sorted()
        for name in duplicates {
            found.append("Two fields are both called '\(name)'.")
        }
        return found
    }

    var isValid: Bool { problems.isEmpty }

    // MARK: - Identity

    /// Stable JSON rendering, used for hashing.
    ///
    /// Key order and number formatting are fixed so that a schema which is
    /// semantically unchanged hashes the same across machines, even if the file
    /// was reformatted. This matches the Python reference's `canonical()`.
    var canonical: String {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        guard let data = try? encoder.encode(self) else { return "" }
        return String(data: data, encoding: .utf8) ?? ""
    }

    var hash: String {
        let digest = SHA256.hash(data: Data(canonical.utf8))
        return digest.map { String(format: "%02x", $0) }.joined()
    }

    var shortHash: String { String(hash.prefix(12)) }

    // MARK: - Serialisation

    func jsonData() throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        return try encoder.encode(self)
    }

    static func load(from url: URL) throws -> ExtractionSchema {
        let data = try Data(contentsOf: url)
        return try JSONDecoder().decode(ExtractionSchema.self, from: data)
    }

    static func isIdentifier(_ value: String) -> Bool {
        guard let first = value.first, first.isLetter || first == "_" else { return false }
        return value.allSatisfy { $0.isLetter || $0.isNumber || $0 == "_" }
    }

    /// A schema to start from, shown the first time the app is opened.
    static let starter = ExtractionSchema(
        name: "example_study",
        version: 1,
        description: "A starter schema. Replace these fields with your own.",
        instructions: """
        These documents are annual reports filed by European banks. Figures are \
        consolidated unless stated otherwise. Where a statement shows two years \
        side by side, the current reporting period is the left-hand column.
        """,
        fields: [
            FieldSpec(name: "entity_name", type: .string,
                      description: "Legal name of the reporting entity, as printed on the cover.",
                      required: true),
            FieldSpec(name: "reporting_date", type: .date,
                      description: "Balance sheet date of the period being reported.",
                      required: true),
            FieldSpec(name: "total_assets", type: .currency,
                      description: "Total consolidated assets at the reporting date.",
                      guidance: "Take the consolidated balance sheet, not the parent-only one. "
                              + "Copy the figure exactly as printed, including its scale word.",
                      unit: "millions",
                      examples: ["EUR 1,284.6 million", "1.284,6"]),
            FieldSpec(name: "auditor", type: .enumeration,
                      description: "Firm signing the audit opinion.",
                      choices: ["Deloitte", "EY", "KPMG", "PwC", "BDO", "other", "not stated"]),
            FieldSpec(name: "going_concern_flag", type: .boolean,
                      description: "True if the report contains a material uncertainty related "
                                 + "to going concern."),
        ]
    )
}
