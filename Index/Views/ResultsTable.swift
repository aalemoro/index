//
//  ResultsTable.swift
//  Index
//
//  The extracted values for the selected document.
//
//  One row per field rather than one row per document. A per-document table
//  would be the obvious shape for an export, but on screen it hides exactly
//  what the user is here to check: the cells that did *not* make it, and why.
//  The wide, one-row-per-document form is what `Export Data as CSV` produces.
//

import SwiftUI

struct ResultsTable: View {

    @Environment(AppState.self) private var state
    @State private var showOnlyProblems = false

    var body: some View {
        @Bindable var state = state

        Group {
            if state.documents.isEmpty {
                EmptyPane(
                    symbol: "tablecells",
                    title: "Nothing to show yet",
                    message: "Add PDFs and press Extract. Every value that comes back will "
                           + "carry the passage it was read from."
                )
            } else if state.selectedResult == nil {
                EmptyPane(
                    symbol: "play.circle",
                    title: "Not extracted yet",
                    message: state.runBlocker
                        ?? "Press Extract to run \(state.schema.name) over "
                         + "\(state.documents.count) document\(state.documents.count == 1 ? "" : "s")."
                )
            } else {
                table
            }
        }
    }

    private var table: some View {
        @Bindable var state = state
        let result = state.selectedResult!
        let rows = visibleRows(for: result)

        return VStack(spacing: 0) {
            List(selection: $state.selectedFieldName) {
                ForEach(rows) { row in
                    FieldRow(field: row.field, result: row.result)
                        .tag(row.id)
                }
            }
            .listStyle(.inset(alternatesRowBackgrounds: true))

            Divider()
            footer(for: result)
        }
        .toolbar {
            ToolbarItem(placement: .automatic) {
                Toggle(isOn: $showOnlyProblems) {
                    Label("Needs review", systemImage: "exclamationmark.triangle")
                }
                .toggleStyle(.button)
                .help("Show only the cells that were withheld or flagged")
            }
        }
    }

    private struct Row: Identifiable {
        let field: FieldSpec
        let result: FieldResult?
        var id: String { field.name }
    }

    private func visibleRows(for result: DocumentResult) -> [Row] {
        state.schema.fields
            .map { Row(field: $0, result: result.fields[$0.name]) }
            .filter { !showOnlyProblems || ($0.result?.status.needsReview ?? false) }
    }

    private func footer(for result: DocumentResult) -> some View {
        HStack(spacing: 14) {
            ForEach(CellStatus.allCases, id: \.self) { status in
                let count = result.statusCounts()[status] ?? 0
                if count > 0 {
                    HStack(spacing: 4) {
                        Image(systemName: Theme.symbol(for: status))
                            .foregroundStyle(Theme.color(for: status))
                        Text("\(count)").monospacedDigit()
                        Text(status.label)
                    }
                    .font(.caption)
                    .help(status.explanation)
                }
            }
            Spacer()
            if result.calls > 0 {
                Text("\(result.calls) request\(result.calls == 1 ? "" : "s") · "
                     + "\(result.promptTokens + result.completionTokens) tokens · "
                     + String(format: "%.1fs", result.duration))
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .background(.bar)
    }
}

// MARK: - Row

private struct FieldRow: View {

    let field: FieldSpec
    let result: FieldResult?

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Image(systemName: field.type.symbolName)
                .foregroundStyle(.tertiary)
                .frame(width: 16)

            VStack(alignment: .leading, spacing: 2) {
                Text(field.name)
                    .font(.system(.body, design: .monospaced))
                if !field.description.isEmpty {
                    Text(field.description)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
            }
            .frame(minWidth: 170, alignment: .leading)

            Spacer(minLength: 8)

            VStack(alignment: .trailing, spacing: 2) {
                if let result, result.isAccepted {
                    Text(result.displayValue)
                        .font(.system(.body, design: .rounded, weight: .medium))
                        .monospacedDigit()
                        .textSelection(.enabled)
                } else {
                    Text("—")
                        .foregroundStyle(.tertiary)
                }
                if let result, let page = result.page {
                    Text("page \(page)")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }
            .frame(minWidth: 110, alignment: .trailing)

            if let result {
                HStack(spacing: 4) {
                    if result.isAmbiguous {
                        Image(systemName: "questionmark.diamond")
                            .foregroundStyle(.orange)
                            .help(result.reason.isEmpty
                                  ? "This value carries a caveat."
                                  : result.reason)
                    }
                    StatusPill(status: result.status, compact: true)
                }
                .frame(width: 46, alignment: .trailing)
            } else {
                Color.clear.frame(width: 46, height: 1)
            }
        }
        .padding(.vertical, 4)
        .help(result?.reason ?? field.description)
    }
}
