//
//  Exporter.swift
//  Index
//
//  Writing results out, in the same shapes the command-line tool produces.
//
//  Three, because three different people need this data.
//
//  **Wide CSV** -- one row per document, one column per field, plus a page and
//  a status column for each. This is the analysis dataset; it goes straight
//  into Stata, R or pandas.
//
//  **Long provenance CSV** -- one row per cell, carrying the evidence quote,
//  the character span and the grounding method. This is the audit trail.
//
//  **JSON** -- everything, including the cells that were rejected and why.
//
//  Values that were not accepted are empty in the wide export and present, with
//  their status, in the other two. Silently exporting an ungrounded value into
//  the analysis dataset would defeat the point of grounding it.
//

import Foundation
import UniformTypeIdentifiers

enum Exporter {

    enum Kind {
        case wide
        case provenance
        case json

        var suggestedFilename: String {
            switch self {
            case .wide: return "data.csv"
            case .provenance: return "provenance.csv"
            case .json: return "results.json"
            }
        }

        var contentType: UTType {
            self == .json ? .json : .commaSeparatedText
        }
    }

    static func write(kind: Kind,
                      results: [DocumentResult],
                      schema: ExtractionSchema,
                      to url: URL) throws {
        let data: Data
        switch kind {
        case .wide:
            data = Data(csv(rows: wideRows(results: results, schema: schema)).utf8)
        case .provenance:
            data = Data(csv(rows: longRows(results: results, schema: schema)).utf8)
        case .json:
            data = try json(results: results, schema: schema)
        }
        try data.write(to: url, options: .atomic)
    }

    // MARK: - Rows

    static func wideRows(results: [DocumentResult],
                         schema: ExtractionSchema) -> [[(String, String)]] {
        results.map { result in
            var row: [(String, String)] = [
                ("document", result.documentName),
                ("sha256", result.sha256),
                ("pages", String(result.pageCount)),
            ]
            for name in schema.fieldNames {
                let cell = result.fields[name]
                row.append((name, cell?.isAccepted == true ? cell!.displayValue : ""))
                row.append(("\(name)__page", cell?.isAccepted == true
                            ? (cell?.page.map(String.init) ?? "") : ""))
                row.append(("\(name)__status", cell?.status.rawValue ?? "missing"))
            }
            return row
        }
    }

    static func longRows(results: [DocumentResult],
                         schema: ExtractionSchema) -> [[(String, String)]] {
        var rows: [[(String, String)]] = []
        for result in results {
            for name in schema.fieldNames {
                guard let cell = result.fields[name] else { continue }
                let span = cell.grounding?.span
                rows.append([
                    ("document", result.documentName),
                    ("sha256", result.sha256),
                    ("field", name),
                    ("status", cell.status.rawValue),
                    ("accepted", cell.isAccepted ? "1" : "0"),
                    ("value", cell.isAccepted ? cell.displayValue : ""),
                    ("raw_value", cell.rawValue),
                    ("page", span.map { String($0.page) } ?? ""),
                    ("char_start", span.map { String($0.charStart) } ?? ""),
                    ("char_end", span.map { String($0.charEnd) } ?? ""),
                    ("grounding_method", cell.grounding?.method.rawValue ?? ""),
                    ("grounding_ratio", cell.grounding.map { String(format: "%.4f", $0.ratio) } ?? ""),
                    ("ambiguous", cell.isAmbiguous ? "1" : "0"),
                    ("evidence", flatten(cell.evidence)),
                    ("source_text", flatten(span?.text ?? "")),
                    ("reason", cell.reason),
                ])
            }
        }
        return rows
    }

    // MARK: - Encoding

    /// RFC 4180 CSV. Fields containing a comma, a quote or a newline are quoted
    /// and internal quotes doubled -- evidence passages routinely contain all
    /// three, and a naive join corrupts the file in a way that only shows up
    /// once someone tries to read it.
    static func csv(rows: [[(String, String)]]) -> String {
        guard let header = rows.first else { return "" }
        var lines = [header.map { escape($0.0) }.joined(separator: ",")]
        for row in rows {
            lines.append(row.map { escape($0.1) }.joined(separator: ","))
        }
        return lines.joined(separator: "\n") + "\n"
    }

    private static func escape(_ value: String) -> String {
        guard value.contains(",") || value.contains("\"") || value.contains("\n")
                || value.contains("\r") else { return value }
        return "\"" + value.replacingOccurrences(of: "\"", with: "\"\"") + "\""
    }

    static func json(results: [DocumentResult], schema: ExtractionSchema) throws -> Data {
        var payload: [String: Any] = [
            "schema": [
                "name": schema.name,
                "version": schema.version,
                "hash": schema.hash,
            ],
            "generated_at": ISO8601DateFormatter().string(from: Date()),
            "generated_by": "Index for macOS \(Bundle.main.shortVersion)",
        ]

        payload["results"] = results.map { result -> [String: Any] in
            var fields: [String: Any] = [:]
            for (name, cell) in result.fields {
                var entry: [String: Any] = [
                    "field": name,
                    "status": cell.status.rawValue,
                    "raw_value": cell.rawValue,
                    "evidence": cell.evidence,
                    "reason": cell.reason,
                    "ambiguous": cell.isAmbiguous,
                ]
                entry["value"] = cell.isAccepted ? cell.displayValue : NSNull()
                if let span = cell.grounding?.span {
                    entry["page"] = span.page
                    entry["span"] = [span.charStart, span.charEnd]
                    entry["source_text"] = span.text
                }
                if let grounding = cell.grounding {
                    entry["grounding"] = [
                        "grounded": grounding.grounded,
                        "method": grounding.method.rawValue,
                        "ratio": grounding.ratio,
                        "occurrences": grounding.occurrences,
                        "note": grounding.note,
                    ]
                }
                fields[name] = entry
            }
            return [
                "document": [
                    "name": result.documentName,
                    "sha256": result.sha256,
                    "pages": result.pageCount,
                ],
                "fields": fields,
                "usage": [
                    "prompt_tokens": result.promptTokens,
                    "completion_tokens": result.completionTokens,
                    "calls": result.calls,
                    "seconds": result.duration,
                ],
                "errors": result.errors,
                "json_repairs": result.jsonRepairs,
            ]
        }

        return try JSONSerialization.data(
            withJSONObject: payload,
            options: [.prettyPrinted, .sortedKeys]
        )
    }

    private static func flatten(_ text: String) -> String {
        text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }
}
