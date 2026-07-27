//
//  JSONRecovery.swift
//  Index
//
//  Getting JSON back out of a language model.
//
//  Even with constrained decoding, responses arrive wrapped in code fences,
//  with a preamble ("Here is the extracted data:"), with a trailing comma, or
//  truncated mid-object because the token budget ran out. Failing the whole
//  document over any of these wastes a paid call and, worse, biases the
//  resulting dataset towards documents that happened to elicit tidy formatting.
//
//  Every repair here is strictly syntactic. Nothing invents, guesses or fills
//  in a value: if a field is missing from the response it stays missing.
//

import Foundation

enum JSONRecovery {

    /// Which repair, if any, was needed. Recorded in the run manifest, because
    /// a run in which most responses needed repair is a run whose token limit
    /// or JSON mode is misconfigured, and that should be visible.
    enum Method: String {
        case direct, fenced, scan, repaired, closed
    }

    enum RecoveryError: LocalizedError {
        case empty
        case unreadable(String)

        var errorDescription: String? {
            switch self {
            case .empty:
                return "The model returned an empty response."
            case .unreadable(let preview):
                return "No JSON object could be read from the model's response: \(preview)"
            }
        }
    }

    /// Parse a model response into a dictionary.
    static func parse(_ text: String) throws -> (payload: [String: Any], method: Method) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { throw RecoveryError.empty }

        // 1. It is already valid JSON.
        if let payload = object(from: trimmed) { return (payload, .direct) }

        // 2. It is fenced.
        if let fenced = fencedBody(of: trimmed), let payload = object(from: fenced) {
            return (payload, .fenced)
        }

        // 3. There is an object somewhere inside prose.
        if let candidate = firstBalancedObject(in: trimmed) {
            if let payload = object(from: candidate) { return (payload, .scan) }

            // 4. Syntactic repairs on that candidate.
            let repaired = removingTrailingCommas(candidate)
            if let payload = object(from: repaired) { return (payload, .repaired) }
        }

        // 5. Truncated mid-object: close the open brackets and retry.
        if let closed = closingBrackets(of: trimmed), let payload = object(from: closed) {
            return (payload, .closed)
        }

        throw RecoveryError.unreadable(String(trimmed.prefix(200)))
    }

    // MARK: - Steps

    private static func object(from text: String) -> [String: Any]? {
        guard let data = text.data(using: .utf8),
              let value = try? JSONSerialization.jsonObject(with: data),
              let dictionary = value as? [String: Any] else { return nil }
        return dictionary
    }

    private static func fencedBody(of text: String) -> String? {
        guard let open = text.range(of: "```") else { return nil }
        var body = text[open.upperBound...]
        if let newline = body.firstIndex(of: "\n") {
            let firstLine = body[body.startIndex..<newline].trimmingCharacters(in: .whitespaces)
            if firstLine.lowercased() == "json" || firstLine.isEmpty {
                body = body[body.index(after: newline)...]
            }
        }
        guard let close = body.range(of: "```") else { return nil }
        return String(body[body.startIndex..<close.lowerBound])
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// The first `{...}` whose braces balance, ignoring braces inside strings.
    private static func firstBalancedObject(in text: String) -> String? {
        let characters = Array(text)
        guard let start = characters.firstIndex(of: "{") else { return nil }
        var depth = 0
        var inString = false
        var escaped = false

        for index in start..<characters.count {
            let character = characters[index]
            if inString {
                if escaped { escaped = false }
                else if character == "\\" { escaped = true }
                else if character == "\"" { inString = false }
                continue
            }
            switch character {
            case "\"": inString = true
            case "{": depth += 1
            case "}":
                depth -= 1
                if depth == 0 { return String(characters[start...index]) }
            default: break
            }
        }
        return nil
    }

    private static func removingTrailingCommas(_ text: String) -> String {
        var out: [Character] = []
        var inString = false
        var escaped = false
        for character in text {
            if inString {
                out.append(character)
                if escaped { escaped = false }
                else if character == "\\" { escaped = true }
                else if character == "\"" { inString = false }
                continue
            }
            if character == "\"" { inString = true }
            if character == "}" || character == "]" {
                while let last = out.last, last == "," || last.isWhitespace {
                    if last == "," { out.removeLast(); break }
                    out.removeLast()
                }
            }
            out.append(character)
        }
        return String(out)
    }

    /// Close an object truncated by the token limit.
    ///
    /// The guiding rule is that recovery may keep complete entries and must
    /// drop incomplete ones. Naively appending the missing brackets does not
    /// satisfy that: a response cut off at `"total_assets": {"val` would close
    /// to `"total_assets": {}`, and an empty object reads downstream as a field
    /// the model considered and found absent. That is a fabricated observation,
    /// and a fabricated *absence* is the most dangerous kind, because nothing
    /// about it looks wrong.
    private static func closingBrackets(of text: String) -> String? {
        guard let start = text.firstIndex(of: "{") else { return nil }
        let body = String(text[start...])
        guard !neededClosers(of: body).isEmpty else { return nil }

        let trimmed = trimIncompleteTail(of: body)
        let closers = neededClosers(of: trimmed)
        guard !closers.isEmpty else { return nil }
        return trimmed + closers.joined()
    }

    /// Closing brackets required to balance `text`, outermost last.
    private static func neededClosers(of text: String) -> [String] {
        var stack: [String] = []
        var inString = false
        var escaped = false
        for character in text {
            if inString {
                if escaped { escaped = false }
                else if character == "\\" { escaped = true }
                else if character == "\"" { inString = false }
                continue
            }
            switch character {
            case "\"": inString = true
            case "{": stack.append("}")
            case "[": stack.append("]")
            case "}", "]": if !stack.isEmpty { stack.removeLast() }
            default: break
            }
        }
        return stack.reversed()
    }

    /// Walk back to the last point at which the JSON was still well formed.
    private static func trimIncompleteTail(of body: String) -> String {
        var text = droppingUnterminatedString(body)

        while true {
            text = String(text.reversed().drop { $0.isWhitespace }.reversed())
            if text.hasSuffix(",") {
                text = String(text.dropLast())
                continue
            }
            if text.hasSuffix(":") {
                text = droppingDanglingKey(text)
                continue
            }
            if text.hasSuffix("{") || text.hasSuffix("[") {
                // An empty container is a valid stopping point unless it was
                // opened as the value of a key, which then has no value yet.
                let before = String(text.dropLast()).trimmingTrailingWhitespace()
                if before.hasSuffix(":") {
                    text = droppingDanglingKey(before)
                    continue
                }
                return text
            }
            if text.hasSuffix("\""), isDanglingKey(text) {
                text = droppingKeyString(text)
                continue
            }
            return text
        }
    }

    private static func droppingUnterminatedString(_ body: String) -> String {
        let characters = Array(body)
        var inString = false
        var escaped = false
        var openedAt = -1
        for (index, character) in characters.enumerated() {
            if inString {
                if escaped { escaped = false }
                else if character == "\\" { escaped = true }
                else if character == "\"" { inString = false }
                continue
            }
            if character == "\"" {
                inString = true
                openedAt = index
            }
        }
        guard inString, openedAt >= 0 else { return body }
        return String(characters[0..<openedAt])
    }

    /// Index of the opening quote of the string literal `text` ends with.
    private static func stringStart(of text: String) -> Int? {
        let characters = Array(text)
        guard characters.last == "\"" else { return nil }
        var index = characters.count - 2
        while index >= 0 {
            if characters[index] == "\"" {
                var backslashes = 0
                var scan = index - 1
                while scan >= 0, characters[scan] == "\\" {
                    backslashes += 1
                    scan -= 1
                }
                if backslashes % 2 == 0 { return index }
            }
            index -= 1
        }
        return nil
    }

    private static func isDanglingKey(_ text: String) -> Bool {
        guard let opening = stringStart(of: text) else { return false }
        let before = String(Array(text)[0..<opening]).trimmingTrailingWhitespace()
        return before.hasSuffix("{") || before.hasSuffix(",")
    }

    private static func droppingKeyString(_ text: String) -> String {
        guard let opening = stringStart(of: text) else { return text }
        var head = String(Array(text)[0..<opening]).trimmingTrailingWhitespace()
        if head.hasSuffix(",") { head = String(head.dropLast()).trimmingTrailingWhitespace() }
        return head
    }

    /// Remove a trailing `"key":` and any comma that preceded it.
    private static func droppingDanglingKey(_ text: String) -> String {
        guard let colon = text.lastIndex(of: ":") else { return text }
        var head = droppingKeyString(String(text[text.startIndex..<colon]).trimmingTrailingWhitespace())
        if head.hasSuffix(",") { head = String(head.dropLast()).trimmingTrailingWhitespace() }
        return head
    }
}

private extension String {
    func trimmingTrailingWhitespace() -> String {
        var copy = self
        while let last = copy.last, last.isWhitespace { copy.removeLast() }
        return copy
    }
}
