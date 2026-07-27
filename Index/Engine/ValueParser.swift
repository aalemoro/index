//
//  ValueParser.swift
//  Index
//
//  Typed parsing of extracted values, and checking them against their evidence.
//
//  A port of `index/values.py`. Grounding proves the model quoted a real
//  passage; it does not prove the model read that passage correctly. Quoting
//  "total net revenue of EUR 1,284.6 million" and reporting 1248.6 is a
//  transposition the quote itself refutes, and `supports(_:evidence:field:)`
//  is what catches it.
//

import Foundation

/// A raw model output turned into a typed value.
///
/// `Hashable` because `FieldResult` is, and `FieldResult` is because SwiftUI
/// selection and diffing want it. Every payload here is a value type with a
/// synthesised conformance, so nothing is being promised that cannot be kept.
struct ParsedValue: Hashable {
    enum Value: Hashable {
        case number(Double)
        case integer(Int)
        case text(String)
        case date(String)      // ISO 8601, yyyy-MM-dd
        case boolean(Bool)
    }

    let value: Value?
    let raw: String
    let isValid: Bool
    let error: String
    let isAmbiguous: Bool
    let note: String

    init(value: Value?, raw: String, isValid: Bool,
         error: String = "", isAmbiguous: Bool = false, note: String = "") {
        self.value = value
        self.raw = raw
        self.isValid = isValid
        self.error = error
        self.isAmbiguous = isAmbiguous
        self.note = note
    }

    static func failure(_ raw: String, _ error: String) -> ParsedValue {
        ParsedValue(value: nil, raw: raw, isValid: false, error: error)
    }

    /// The value as it should appear in an exported table.
    var display: String {
        switch value {
        case .number(let d):
            return d == d.rounded() && abs(d) < 1e15
                ? String(format: "%.0f", d)
                : String(format: "%g", d)
        case .integer(let i): return String(i)
        case .text(let s), .date(let s): return s
        case .boolean(let b): return b ? "true" : "false"
        case nil: return ""
        }
    }

    var doubleValue: Double? {
        switch value {
        case .number(let d): return d
        case .integer(let i): return Double(i)
        default: return nil
        }
    }
}

enum ValueParser {

    // MARK: - Scales

    /// Multipliers applied when a figure carries a scale word.
    static let scaleWords: [String: Double] = [
        "hundred": 1e2, "hundreds": 1e2,
        "thousand": 1e3, "thousands": 1e3, "k": 1e3,
        "million": 1e6, "millions": 1e6, "mln": 1e6, "mn": 1e6, "m": 1e6,
        "milione": 1e6, "milioni": 1e6,
        "billion": 1e9, "billions": 1e9, "bn": 1e9, "bln": 1e9, "b": 1e9,
        "miliardo": 1e9, "miliardi": 1e9,
        "trillion": 1e12, "trillions": 1e12, "tn": 1e12,
        "crore": 1e7, "lakh": 1e5,
    ]

    /// Named units a schema field can request its output in.
    static let unitFactors: [String: Double] = [
        "units": 1, "ones": 1, "thousands": 1e3,
        "millions": 1e6, "billions": 1e9, "percent": 1,
    ]

    private static let percentWords: Set<String> = ["%", "percent", "per cent"]
    private static let basisPointWords: Set<String> = ["bps", "basis points"]

    // MARK: - Regular expressions

    private static let currency = "(?:[$\u{20AC}\u{00A3}\u{00A5}\u{20B9}]|\\b(?:usd|eur|gbp|jpy|chf|cny|inr|cad|aud|sek|nok|dkk)\\b)"

    /// Longest alternative first, so "million" is never matched as "m".
    private static let scaleAlternation =
        "percent|per cent|bps|basis points|hundreds?|thousands?|"
        + "millions?|milioni?|miliardi?|billions?|trillions?|"
        + "mln|mn|bln|bn|tn|crore|lakh|k|m|b"

    /// A number with either grouping convention, optionally parenthesised
    /// (accounting negative), signed, scaled and currency-marked.
    ///
    /// Python's version uses a conditional group to require a closing
    /// parenthesis when an opening one matched. ICU has no conditionals, so
    /// both parentheses are optional here and the value is treated as negative
    /// only when both are present -- which produces the same answer, including
    /// on an unbalanced "(1,234".
    static let numberPattern: NSRegularExpression = {
        let pattern = """
        (\\()?\\s*(\(currency))?\\s*([-+\u{2212}])?\\s*\
        (\\d{1,3}(?:[.,][ \u{00A0}]?\\d{3})+(?:[.,]\\d+)?|\\d{1,3}(?:[ \u{00A0}]\\d{3})+(?:[.,]\\d+)?|\\d+(?:[.,]\\d+)?)\
        (?:\\s*(%|(?:\(scaleAlternation))\\b))?\
        \\s*(\(currency))?\\s*(\\))?
        """
        // swiftlint:disable:next force_try
        return try! NSRegularExpression(pattern: pattern, options: [.caseInsensitive])
    }()

    private enum Group: Int {
        case parenOpen = 1, currencyPre, sign, digits, scale, currencyPost, parenClose
    }

    // MARK: - Numbers

    /// A single number found in `raw`.
    ///
    /// - Parameters:
    ///   - unit: the unit the schema wants the result in.
    ///   - allowPercent: when false, a trailing `%` is an error rather than a
    ///     unit, which catches a model returning a margin where a level was asked for.
    ///   - defaultScale: the scale to assume when the figure carries no scale
    ///     word of its own -- the "in thousands of pounds" that appears once in
    ///     a column header and never again. An inline scale word always wins.
    static func parseNumber(_ raw: String,
                            unit: String = "units",
                            allowPercent: Bool = true,
                            defaultScale: String = "") -> ParsedValue {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return .failure(text, "empty value") }

        let range = NSRange(text.startIndex..., in: text)
        guard let match = numberPattern.firstMatch(in: text, range: range) else {
            return .failure(text, "no number found in value")
        }

        let digits = capture(match, .digits, in: text) ?? ""
        guard let (magnitude, ambiguous) = stripGrouping(digits) else {
            return .failure(text, "unparseable number '\(digits)'")
        }

        let scaleWord = capture(match, .scale, in: text)?.lowercased()
        let (factor, isPercent) = scaleFactor(scaleWord)
        if isPercent && !allowPercent {
            return .failure(text, "percentage supplied where a level was expected")
        }

        var value = magnitude
        var inferred = false
        if !isPercent && scaleWord == nil && !defaultScale.isEmpty {
            let declared = unitFactors[defaultScale.lowercased()] ?? 1
            value *= declared
            inferred = declared != 1
        } else {
            value *= factor
        }

        let sign = capture(match, .sign, in: text)
        let parenthesised = capture(match, .parenOpen, in: text) != nil
            && capture(match, .parenClose, in: text) != nil
        if sign == "-" || sign == "\u{2212}" || parenthesised { value = -value }

        if !isPercent {
            guard let target = unitFactors[unit.lowercased()] else {
                return .failure(text, "unknown unit '\(unit)'")
            }
            value /= target
        }

        var notes: [String] = []
        if ambiguous { notes.append("thousands separator ambiguous (read as grouping)") }
        if inferred { notes.append("no inline scale word; read as \(defaultScale) per the schema") }

        return ParsedValue(value: .number(value), raw: text, isValid: true,
                           isAmbiguous: ambiguous, note: notes.joined(separator: "; "))
    }

    /// Every number in `text`, expressed in `unit`, paired with whether the
    /// reading came from a scale word printed beside the figure (`true`) or
    /// rests on an assumption (`false`).
    static func numbers(in text: String,
                        unit: String = "units",
                        defaultScale: String = "") -> [(value: Double, inline: Bool)] {
        var results: [(value: Double, inline: Bool)] = []
        let target = unitFactors[unit.lowercased()] ?? 1
        let assumed: [Double] = [1, 1e3, 1e6, 1e9]
        let range = NSRange(text.startIndex..., in: text)

        numberPattern.enumerateMatches(in: text, range: range) { match, _, _ in
            guard let match else { return }
            guard let digits = capture(match, .digits, in: text),
                  let (magnitude, _) = stripGrouping(digits) else { return }

            let sign = capture(match, .sign, in: text)
            let parenthesised = capture(match, .parenOpen, in: text) != nil
                && capture(match, .parenClose, in: text) != nil
            let signed = (sign == "-" || sign == "\u{2212}" || parenthesised) ? -magnitude : magnitude

            let scaleWord = capture(match, .scale, in: text)?.lowercased()
            let (factor, isPercent) = scaleFactor(scaleWord)

            if isPercent {
                results.append((signed * factor, true))
                return
            }
            if scaleWord != nil {
                results.append((signed * factor / target, true))
                return
            }
            if !defaultScale.isEmpty {
                let declared = unitFactors[defaultScale.lowercased()] ?? 1
                results.append((signed * declared / target, false))
            }
            for multiple in assumed {
                results.append((signed * multiple / target, false))
            }
        }
        return results
    }

    /// Interpret a digit string under either grouping convention.
    ///
    /// The second element flags genuine ambiguity: "1,234" is 1234 under US
    /// convention and 1.234 under European. It is read as grouping, which is
    /// overwhelmingly right in financial documents, and the ambiguity is
    /// surfaced rather than hidden.
    static func stripGrouping(_ digits: String) -> (value: Double, ambiguous: Bool)? {
        let compact = digits.replacingOccurrences(of: " ", with: "")
            .replacingOccurrences(of: "\u{00A0}", with: "")
        let commas = compact.filter { $0 == "," }.count
        let dots = compact.filter { $0 == "." }.count

        if commas > 0 && dots > 0 {
            let lastComma = compact.lastIndex(of: ",")!
            let lastDot = compact.lastIndex(of: ".")!
            let decimal: Character = lastComma > lastDot ? "," : "."
            let group: Character = decimal == "," ? "." : ","
            let cleaned = compact
                .replacingOccurrences(of: String(group), with: "")
                .replacingOccurrences(of: String(decimal), with: ".")
            return Double(cleaned).map { ($0, false) }
        }

        if commas > 0 || dots > 0 {
            let separator: Character = commas > 0 ? "," : "."
            let count = max(commas, dots)
            let parts = compact.split(separator: separator, omittingEmptySubsequences: false)
            if count > 1 {
                let cleaned = compact.replacingOccurrences(of: String(separator), with: "")
                return Double(cleaned).map { ($0, false) }
            }
            if let tail = parts.last, let head = parts.first,
               tail.count == 3, head.count <= 3 {
                let cleaned = compact.replacingOccurrences(of: String(separator), with: "")
                return Double(cleaned).map { ($0, true) }
            }
            let cleaned = separator == ","
                ? compact.replacingOccurrences(of: ",", with: ".")
                : compact
            return Double(cleaned).map { ($0, false) }
        }

        return Double(compact).map { ($0, false) }
    }

    private static func scaleFactor(_ scale: String?) -> (factor: Double, isPercent: Bool) {
        guard let scale else { return (1, false) }
        let key = scale.trimmingCharacters(in: .whitespaces).lowercased()
        if percentWords.contains(key) { return (1, true) }
        if basisPointWords.contains(key) { return (0.01, true) }
        return (scaleWords[key] ?? 1, false)
    }

    // MARK: - Dates

    private static let monthNames: [String: Int] = [
        "january": 1, "jan": 1, "gennaio": 1, "enero": 1, "janvier": 1,
        "february": 2, "feb": 2, "febbraio": 2, "febrero": 2, "fevrier": 2,
        "march": 3, "mar": 3, "marzo": 3, "mars": 3,
        "april": 4, "apr": 4, "aprile": 4, "abril": 4, "avril": 4,
        "may": 5, "maggio": 5, "mayo": 5, "mai": 5,
        "june": 6, "jun": 6, "giugno": 6, "junio": 6, "juin": 6,
        "july": 7, "jul": 7, "luglio": 7, "julio": 7, "juillet": 7,
        "august": 8, "aug": 8, "agosto": 8, "aout": 8,
        "september": 9, "sep": 9, "sept": 9, "settembre": 9, "septiembre": 9, "septembre": 9,
        "october": 10, "oct": 10, "ottobre": 10, "octubre": 10, "octobre": 10,
        "november": 11, "nov": 11, "novembre": 11, "noviembre": 11,
        "december": 12, "dec": 12, "dicembre": 12, "diciembre": 12, "decembre": 12,
    ]

    private static let monthAlternation = monthNames.keys
        .sorted { $0.count == $1.count ? $0 < $1 : $0.count > $1.count }
        .joined(separator: "|")

    private static let isoDate = regex("\\b(\\d{4})-(\\d{2})-(\\d{2})\\b")
    private static let numericDate = regex("\\b(\\d{1,2})[/.\\-](\\d{1,2})[/.\\-](\\d{2,4})\\b")
    private static let textDateDMY = regex(
        "\\b(\\d{1,2})(?:st|nd|rd|th)?\\s+(?:of\\s+)?(\(monthAlternation))\\.?,?\\s+(\\d{4})\\b")
    private static let textDateMDY = regex(
        "\\b(\(monthAlternation))\\.?\\s+(\\d{1,2})(?:st|nd|rd|th)?,?\\s+(\\d{4})\\b")

    /// Parse a date into an ISO `yyyy-MM-dd` string.
    ///
    /// - Parameter dayFirst: how to read a numeric date whose first two
    ///   components are both at most 12. European documents are day-first, US
    ///   filings are not; genuinely ambiguous dates are flagged either way.
    static func parseDate(_ raw: String, dayFirst: Bool = true) -> ParsedValue {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return .failure(text, "empty value") }
        let range = NSRange(text.startIndex..., in: text)

        if let match = isoDate.firstMatch(in: text, range: range) {
            return buildDate(int(match, 1, in: text), int(match, 2, in: text), int(match, 3, in: text), text)
        }
        if let match = textDateDMY.firstMatch(in: text, range: range) {
            let month = monthNames[(group(match, 2, in: text) ?? "").lowercased()] ?? 0
            return buildDate(int(match, 3, in: text), month, int(match, 1, in: text), text)
        }
        if let match = textDateMDY.firstMatch(in: text, range: range) {
            let month = monthNames[(group(match, 1, in: text) ?? "").lowercased()] ?? 0
            return buildDate(int(match, 3, in: text), month, int(match, 2, in: text), text)
        }
        if let match = numericDate.firstMatch(in: text, range: range) {
            let a = int(match, 1, in: text), b = int(match, 2, in: text)
            var year = int(match, 3, in: text)
            if year < 100 { year += year < 70 ? 2000 : 1900 }
            let ambiguous = a <= 12 && b <= 12 && a != b
            let day: Int, month: Int
            if a > 12 { (day, month) = (a, b) }
            else if b > 12 { (day, month) = (b, a) }
            else { (day, month) = dayFirst ? (a, b) : (b, a) }

            let parsed = buildDate(year, month, day, text)
            guard parsed.isValid, ambiguous else { return parsed }
            return ParsedValue(
                value: parsed.value, raw: text, isValid: true, isAmbiguous: true,
                note: "numeric date ambiguous; read as \(dayFirst ? "day-first" : "month-first")"
            )
        }
        return .failure(text, "no recognisable date")
    }

    /// Every date appearing anywhere in `text`, as ISO strings.
    static func dates(in text: String, dayFirst: Bool = true) -> [String] {
        var found: [String] = []
        let range = NSRange(text.startIndex..., in: text)
        for pattern in [isoDate, textDateDMY, textDateMDY, numericDate] {
            pattern.enumerateMatches(in: text, range: range) { match, _, _ in
                guard let match, let substring = group(match, 0, in: text) else { return }
                let parsed = parseDate(substring, dayFirst: dayFirst)
                if parsed.isValid, case .date(let iso)? = parsed.value { found.append(iso) }
            }
        }
        return found
    }

    private static func buildDate(_ year: Int, _ month: Int, _ day: Int, _ raw: String) -> ParsedValue {
        var components = DateComponents()
        components.year = year
        components.month = month
        components.day = day
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        guard month >= 1, month <= 12, day >= 1,
              let date = calendar.date(from: components),
              calendar.component(.day, from: date) == day,
              calendar.component(.month, from: date) == month else {
            return .failure(raw, "invalid date: \(year)-\(month)-\(day)")
        }
        let iso = String(format: "%04d-%02d-%02d", year, month, day)
        return ParsedValue(value: .date(iso), raw: raw, isValid: true)
    }

    // MARK: - Booleans and enums

    private static let trueWords: Set<String> = [
        "true", "yes", "y", "1", "si", "s\u{00EC}", "vero", "affirmative", "present",
    ]
    private static let falseWords: Set<String> = [
        "false", "no", "n", "0", "falso", "negative", "absent", "none",
    ]

    static func parseBoolean(_ raw: String) -> ParsedValue {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if trueWords.contains(text) { return ParsedValue(value: .boolean(true), raw: raw, isValid: true) }
        if falseWords.contains(text) { return ParsedValue(value: .boolean(false), raw: raw, isValid: true) }
        return .failure(raw, "not a boolean: '\(raw)'")
    }

    static func parseEnum(_ raw: String, choices: [String]) -> ParsedValue {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let lowered = text.lowercased()
        if let exact = choices.first(where: { $0.lowercased() == lowered }) {
            return ParsedValue(value: .text(exact), raw: text, isValid: true)
        }
        // Accept an unambiguous prefix, which is how models usually miss.
        let prefixed = choices.filter { !lowered.isEmpty && $0.lowercased().hasPrefix(lowered) }
        if prefixed.count == 1 {
            return ParsedValue(value: .text(prefixed[0]), raw: text, isValid: true,
                               note: "matched '\(prefixed[0])' by prefix")
        }
        return .failure(text, "'\(text)' is not one of \(choices)")
    }

    // MARK: - Coercion

    /// Parse `raw` according to a schema field's declared type.
    static func coerce(_ raw: String, field: FieldSpec) -> ParsedValue {
        switch field.type {
        case .string:
            let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            return text.isEmpty
                ? .failure(text, "empty string")
                : ParsedValue(value: .text(text), raw: text, isValid: true)

        case .number, .currency:
            return parseNumber(raw, unit: field.unit, allowPercent: false,
                               defaultScale: field.sourceScale)

        case .percent:
            return parseNumber(raw, unit: "percent")

        case .integer:
            let parsed = parseNumber(raw, unit: field.unit, allowPercent: false,
                                     defaultScale: field.sourceScale)
            guard parsed.isValid, let double = parsed.doubleValue else { return parsed }
            guard abs(double - double.rounded()) < 1e-9 else {
                return .failure(parsed.raw, "expected an integer")
            }
            return ParsedValue(value: .integer(Int(double.rounded())), raw: parsed.raw,
                               isValid: true, isAmbiguous: parsed.isAmbiguous, note: parsed.note)

        case .date:
            return parseDate(raw, dayFirst: field.dayFirst)

        case .boolean:
            return parseBoolean(raw)

        case .enumeration:
            return parseEnum(raw, choices: field.choices)
        }
    }

    // MARK: - Evidence support

    /// Does `evidence` actually support `parsed`?
    ///
    /// Returns whether it does, plus a reason. A `false` here is the
    /// interesting case: the quote was found in the document, so the model was
    /// reading real text, but the value it reported is not in that text. A
    /// `true` with a non-empty reason means the value is supported only under
    /// an assumed scale, which is accepted but flagged.
    static func supports(_ parsed: ParsedValue,
                         evidence: String,
                         field: FieldSpec) -> (supported: Bool, reason: String) {
        guard parsed.isValid, let value = parsed.value else {
            return (false, "value did not parse")
        }
        guard !evidence.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return (false, "no evidence text")
        }

        switch field.type {
        case .number, .currency, .integer, .percent:
            guard let target = parsed.doubleValue else { return (false, "value did not parse") }
            let unit = field.type == .percent ? "percent" : field.unit
            let candidates = numbers(in: evidence, unit: unit, defaultScale: field.sourceScale)
            guard !candidates.isEmpty else { return (false, "evidence contains no numbers") }

            let tolerance = max(abs(target) * field.relativeTolerance, field.absoluteTolerance)
            let matches = candidates.filter { abs($0.value - target) <= tolerance }
            if matches.contains(where: { $0.inline }) { return (true, "") }
            if !matches.isEmpty {
                return (true, "supported only under an assumed scale: the passage prints the "
                        + "figure without a scale word, so this reading depends on the "
                        + "document's stated convention rather than on the passage alone")
            }
            let nearest = candidates.min { abs($0.value - target) < abs($1.value - target) }!
            return (false, "reported \(format(target)) but evidence contains "
                    + "\(format(nearest.value)) (closest of \(candidates.count) readings)")

        case .date:
            guard case .date(let iso) = value else { return (false, "value did not parse") }
            return dates(in: evidence, dayFirst: field.dayFirst).contains(iso)
                ? (true, "")
                : (false, "date \(iso) does not appear in the evidence")

        case .boolean:
            // A boolean is a judgement about the passage, not a literal in it.
            return (true, "")

        case .enumeration:
            // Enum labels are the analyst's vocabulary, not the document's.
            return (true, "")

        case .string:
            guard case .text(let text) = value else { return (false, "value did not parse") }
            let needle = text.lowercased()
            let haystack = evidence.lowercased().split(separator: " ").joined(separator: " ")
            if haystack.contains(needle) { return (true, "") }
            let tokens = needle.split { !$0.isLetter && !$0.isNumber }
                .map(String.init).filter { $0.count > 2 }
            guard !tokens.isEmpty else { return (false, "empty value") }
            let hits = tokens.filter { haystack.contains($0) }.count
            return Double(hits) / Double(tokens.count) >= 0.7
                ? (true, "")
                : (false, "value does not appear in the evidence passage")
        }
    }

    // MARK: - Small helpers

    private static func format(_ value: Double) -> String {
        value == value.rounded() && abs(value) < 1e15
            ? String(format: "%.0f", value)
            : String(format: "%g", value)
    }

    private static func regex(_ pattern: String) -> NSRegularExpression {
        // swiftlint:disable:next force_try
        try! NSRegularExpression(pattern: pattern, options: [.caseInsensitive])
    }

    private static func capture(_ match: NSTextCheckingResult,
                                _ group: Group,
                                in text: String) -> String? {
        Self.group(match, group.rawValue, in: text)
    }

    private static func group(_ match: NSTextCheckingResult,
                              _ index: Int,
                              in text: String) -> String? {
        guard index < match.numberOfRanges,
              let range = Range(match.range(at: index), in: text) else { return nil }
        return String(text[range])
    }

    private static func int(_ match: NSTextCheckingResult,
                            _ index: Int,
                            in text: String) -> Int {
        Int(group(match, index, in: text) ?? "") ?? 0
    }
}
